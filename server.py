#!/usr/bin/env python3
"""
server.py - the web interface for cs2_scout.

    python server.py            then open http://localhost:8000

GET /                   the page (web/index.html); with Whop sign-in on and no valid session cookie: web/landing.html
                        (also /lol and /sports when released)
GET /api/search?q=      player suggestions from BO3.gg
GET /api/grade?player=&line=&prop=kills|hs&line_type=standard|goblin|demon[&slug=][&match=][&opponent=]
                        the full grade + supporting data

One grade runs at a time (keeps requests to BO3.gg polite). Standard library only.
"""
if __name__ == "__main__" and __import__("sys").platform == "linux":
    __import__("web_allocator").start()      # memory-1225 (SCOUT_JEMALLOC=0 = as before): this process with a memory library that gives room back
import collections
import contextvars
import copy
import gzip
import hashlib
import json
import math
import re
import secrets
import shutil
import os
import sys
import threading
import traceback
import weakref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import html as htmllib
from urllib.parse import parse_qs, quote, urlparse

import time
from datetime import datetime, timedelta, timezone

if __name__ == "__main__":      # before anything heavy is loaded: the note of the process before this one, and an ear for Render's request to stop
    import orderly_stop
    import start_order
    orderly_stop.begin(os.environ.get("CS2_DATA_DIR"))
    start_order.on_signal()

import cpumap                   # what keeps this process busy (admin page only)
import live_offer_controls
import scout_flags

if __name__ == "__main__" and os.environ.get("RENDER"):
    live_offer_controls.start_render()
    # Resolve the verified-history mode before the model fingerprint is computed.
    import perf_n0_2400942
    perf_n0_2400942.start_render()

import cs2_scout
from pick_verdict import verdict, stake_cap_reasons, _CAP_WORDS, _CAP_RE, CAP_WORD_BOOKMAKER   # one verdict for the card, board and ladder
import hltv
import picklog
import platform_rules
import pplink
from offer_contracts import android_member
import slips
import slip_batches
import background_turn           # mem-1224: large background remakes one at a time
import smoke_ns                 # the owner's live smoke-test namespace (X-Load-Test + X-Test-Member): own files, no production log
import tab_trim
import comparison
import prizepicks
import records
import roles
import role_display
import cs2_roles
import underdog
import grade_display
import units_all              # ua-1: a stake on every prop with a Grader side (display/stake layer; SCOUT_UNITS_ALL=0 = off)
import line_chance
import perf_shadow
import whop_auth
import plans                    # membership plans shown on the site (display only; access stays whop_auth)
import reviews                  # member reviews (/reviews): its own SQLite file + photo store; never grades
import ui_v3                    # v3 interface, SCOUT_UI_V3 / owner preview only (web/UI_V3.md); display only, off = nothing changes
import landing_media            # home-hero-1222: the public pages' recording of the app, with byte ranges
import asset_versions           # speed-1222: hash-named scripts and styles kept by the browser (SCOUT_ASSET_VERSIONS)
import legal                    # legal-1210: /terms /privacy /contact (static public pages, always on)
import ai_shield
import seo                      # seo-1210: robots / sitemap / icons / sport pages / X-Robots-Tag (SCOUT_SEO; off = nothing changes)
import bo3
import bo3_bridge
bo3_bridge.install()                                 # br-1205: refused BO3.gg reads -> stored copies (only used on CS2_SOURCE=bo3 rollback)
from bo3 import DATA_DIR, prune, storage_report      # the BO3.gg disk cache tools (no network)
import cs2_source
CS2Data = cs2_source.client     # the CS2 data client: HLTV database (CS2_SOURCE=hltv, default) / BO3.gg (=bo3, rollback)
import letter_containment
import esports_stale          # es-stale-1211: when an esports row stops being actionable (source / forecast time limits)
letter_containment.configure(DATA_DIR)              # lc-1: CS2 / LoL letter containment state (display only)
import esports_cal
esports_cal.configure(DATA_DIR)                     # ec-1: printed chance = calibrated chance (SCOUT_CAL_CHANCE, display layer)

from polymarket import match_odds, upcoming_events
import map_weighted
# CS2_MAP_WEIGHTED (default 0, MODEL_VERSIONS.md mw-1): off = nothing is wrapped and the model tag stays the frozen one;
# "1" = the live CS2 projection uses vm-2's map weighting (fallback to the current projection, reason logged) under its own tag
map_weighted.activate()

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
PORT = int(os.environ.get("PORT", 8000))
# on a host (Railway sets PORT) listen on all interfaces; locally only this computer
HOST = os.environ.get("HOST") or ("0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
# pre-load upcoming matches in the background: on by default on the host, off on a PC
PRELOAD = os.environ.get("PRELOAD", "1" if "PORT" in os.environ else "0") == "1"
PRELOAD_HOURS = 36          # matches starting within this window
PRELOAD_EVERY = 30 * 60     # seconds between passes
REFRESH_AFTER = 6 * 3600    # re-load a player at most every 6 hours
# ---------------------------------------------------------------- load handling (700 at once)
# Grades run side by side (a single global lock once froze every member for ~60 s behind one
# cold look-up). Three layers:
# 1. identical requests share ONE computation, and its answer is reused for RESULT_TTL seconds
#    (a slate drop = hundreds of members grading the same props)
# 2. players already loaded run in the fast lane; players never seen get a few cold slots of
#    their own, so cold look-ups can never fill the fast lane
# 3. the same player is only assembled by one thread at a time (no duplicate BO3.gg fetches)
RESULT_TTL = 60
FAST_SLOTS = threading.BoundedSemaphore(6)    # CPU-bound (one Python core): more threads only thrash
COLD_SLOTS = threading.BoundedSemaphore(3)    # mostly waiting on BO3.gg (4 req/s shared)
WARM_FOR = 6 * 3600
_WARM = {}                                   # player key -> last successful grade time
WARM_FILE = DATA_DIR / ".cache" / "warm_players.json"   # survives restarts/deploys (volume)
_WARM_SAVED = [0.0]


def _load_warm():
    try:
        now = time.time()
        _WARM.update({k: v for k, v in json.loads(WARM_FILE.read_text("utf-8")).items() if now - v < WARM_FOR})
    except Exception:
        pass


def mark_warm(*keys):
    now = time.time()
    for k in keys:
        if k:
            _WARM[k.strip().lower()] = now
    if now - _WARM_SAVED[0] > 30:                # write at most every 30 s
        _WARM_SAVED[0] = now
        try:
            WARM_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = WARM_FILE.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({k: v for k, v in list(_WARM.items()) if now - v < WARM_FOR}), "utf-8")
            os.replace(tmp, WARM_FILE)
        except Exception:
            pass


_load_warm()
WARM_START = {"done": 0, "total": 0, "finished": False}


def warm_start():
    """After a restart/deploy, memory is empty and each player's first grade re-reads ~500 files
    (4-6 s). Reload the most recently used players in the background, newest first, so members
    don't pay that. Uses background priority: members' own look-ups always go first."""
    # a player's HLTV id ("hltvp-7998") stands beside the name for the cards' own look-up; as a name it can never be found
    keys = sorted((k for k in _WARM if not str(k).startswith("hltvp-")), key=_WARM.get, reverse=True)[:400]
    WARM_START["total"] = len(keys)
    seen = set()
    for k in keys:
        try:
            res = cs2_scout.grade(k, 20.5, faceit_key=None, background=True)
            slug = ((res.get("player_block") or {}).get("player") or {}).get("slug")
            if slug in seen:
                continue
            seen.add(slug)
        except Exception:
            pass
        finally:                                       # bug sweep 2026-11-06 #28: a repeat player still counts as done
            WARM_START["done"] += 1
    WARM_START["finished"] = True


_RESULTS, _INFLIGHT, _RG = {}, {}, threading.Lock()
_SEARCH = {}                                  # query -> (time, body, n_results, rows)
_PLAYER_LOCKS, _PLAYER_LOCKS_GUARD = {}, threading.Lock()
RATE_LIMIT = int(os.environ.get("RATE_LIMIT", 60))   # grades per minute per IP (phone carriers share IPs)
_HITS, _HITS_GUARD = {}, threading.Lock()
REQUESTS_SEEN = [0]     # requests started (approximate, unlocked): background work (workspace_auto) waits out member bursts


_STORE = {"at": 0.0, "data": {}, "lock": threading.Lock()}


def storage_cached():
    """Disk usage for /health - scanning the cache folder is slow, so at most once a minute and
    never by two requests at once (400 parallel /health calls used to jam the server)."""
    if time.time() - _STORE["at"] > 60 and _STORE["lock"].acquire(blocking=False):
        try:
            _STORE["data"] = storage_report()
            _STORE["at"] = time.time()
        finally:
            _STORE["lock"].release()
    return _STORE["data"]


def rate_ok(ip):
    now = time.time()
    with _HITS_GUARD:
        if len(_HITS) > 50000:
            _HITS.clear()
        hits = [t for t in _HITS.get(ip, []) if now - t < 60]
        ok = len(hits) < RATE_LIMIT
        if ok:
            hits.append(now)
        _HITS[ip] = hits
        return ok


def player_lock(name):
    key = (name or "").strip().lower()
    with _PLAYER_LOCKS_GUARD:
        if len(_PLAYER_LOCKS) > 5000:
            _PLAYER_LOCKS.clear()
        return _PLAYER_LOCKS.setdefault(key, threading.Lock())


RESULTS_MAX = 20000
RESULTS_MAX_BYTES = int(float(os.environ.get("RESULTS_MEM_MB", "100")) * 1e6)   # 2026-10-18: bodies bounded by bytes too
_RES_BYTES = [0, 0.0]                                 # approx bytes of cached bodies, last re-count time
_SWEPT = [0.0]


def _result_size(value):
    if len(value) > 4:
        return value[4]                               # measured once; recounting must not serialize every cached object
    body = value[2]
    if isinstance(body, (bytes, str)):
        size = len(body)
    elif isinstance(body, (dict, list, tuple)):
        size = __import__("membudget").json_cost(body)  # shared() also stores parsed history/player/board documents
    else:
        size = 2000
    # Encoded entries retain the original body as well as the compressed copy. Count
    # both, even if another entry also references the original (conservative budget).
    if isinstance(value[1], tuple) and value[1] and isinstance(value[1][0], bytes):
        size += len(value[1][0])
    return size


def _current_sheet(entry, now, room):
    """An eviction hint only. No import, lock, second copy or lookup outside shared."""
    if (len(entry) < 4 or entry[1] != 200 or not isinstance(entry[2], bytes) or now >= entry[3]
            or _result_size(entry) > min(8_000_000, RESULTS_MAX_BYTES // 12, room)):
        return False
    wm = sys.modules.get("workspace_markets")
    current = getattr(wm, "_CUT", {}).get("current")
    return (current is not None and current[0] is entry[2] and bool(current[2])
            and 0 <= now - entry[0] < wm.TTL)


def _kept_end(entry):
    """Until when this answer may still stand in for a refusal (its own price and game ends are asked again then), or 0.
    Live 2027-01-01 23:20-23:50Z: the store was full, a large board pushed out the last good team odds and edges as soon as they were a
    few seconds old, and members got 129 "busy" answers in half an hour. SCOUT_TAB_KEEP_0101=0: only current answers are favoured."""
    if os.environ.get("SCOUT_TAB_KEEP_0101", "1").strip().lower() in ("0", "false", "off", "no") or not tab_last_good_on():
        return 0.0
    return (_HARD_END.get(id(entry)) or (0.0,))[0]


def _current_team_display(key, entry, now, room):
    """An eviction hint only, bounded by one small result per supported sport."""
    team = sys.modules.get("team_odds")
    return (len(key) == 2 and key[1] in getattr(team, "SPORTS", ()) and len(entry) >= 4
            and entry[1] == 200 and isinstance(entry[2], bytes) and now >= entry[0]
            and (now < min(entry[3], entry[0] + team.TTL) or now < _kept_end(entry)) and _result_size(entry) <= min(64_000, RESULTS_MAX_BYTES // 1024, room)
            and entry[2].startswith(b'{"sport":"' + key[1].encode() + b'","events":{"'))


_BOARD_SOURCES = {
    # (module, key length, per-sport slot). Never import a module under _RG.
    "ws_board": ("workspace_api", 2, False),
    "ws_lol": ("workspace_lol", 2, False),
    "ws_dota": ("workspace_dota", 1, False),
    "ws_sports": ("workspace_sports", 3, True),
    "ws_expansion": ("workspace_expansion", 3, True),
    "ws_newsports": ("workspace_newsports", 2, True),
}


def _current_board(key, entry, now, limit):
    """Eviction hint only. The adapter already owns this exact body. Dropping its
    shared key releases no board memory but makes the next reader rebuild it.
    No new slot, time extension, wait, price check or alternate delivery path."""
    if not isinstance(key, tuple) or not key:
        return False
    spec = _BOARD_SOURCES.get(key[0])
    if (not spec or len(key) != spec[1] or len(entry) < 4 or entry[1] != 200
            or not isinstance(entry[2], bytes) or not entry[0] <= now < entry[3]
            or _result_size(entry) > limit):
        return False
    snap = getattr(sys.modules.get(spec[0]), "_SNAP", None)
    if spec[2] and isinstance(snap, dict):
        snap = snap.get(key[1])
    return isinstance(snap, dict) and snap.get("body") is entry[2]


def _current_edge_display(key, entry, now, limit):
    """Eviction hint for exact comparison bytes also retained for the first board. No provider calls under _RG."""
    ttl = getattr(sys.modules.get("workspace_market_edge"), "TTL", 0)
    if (len(key) < 2 or len(entry) < 4 or entry[1] != 200 or not isinstance(entry[2], bytes) or _result_size(entry) > limit
            or now < entry[0] or entry[2].endswith(b'"rows":{},"props":{}}')):
        return False
    if now < _kept_end(entry):
        return True                                   # all kept sports share the caller's one allowance
    if now - entry[0] >= ttl or now >= entry[3]:
        return False
    base = key[:3] if key[2:3] == ("epick-withdrawn",) else key[:2]
    last = getattr(sys.modules.get("book_providers"), "_DABBLE_LAST", {}).get(base)
    return (last is not None and last[1] == 200 and last[2] is entry[2] and last[0] == key[len(base):]
            and 0 <= now - last[3] < ttl)


_HARD_END = {}  # id(value tuple in _RESULTS) -> (hard_until_ts, still_valid_fn_or_None[, tab_trim.Copy])


def _fallback_body(hit, now):
    """The body a reader gets in place of a refusal, or None."""
    if not _fallback_ok(hit, now):
        return None
    info = _HARD_END.get(id(hit)) or ()
    if len(info) < 3 or info[2] is None:
        return hit[2]
    if not tab_trim.on():
        return hit[2] if now < info[2].first else None
    try:
        return info[2].get(hit[2], now)
    except Exception:                                       # noqa: BLE001 - a copy that cannot be read is no copy
        return None


def tab_last_good_on():
    """G8d (SCOUT_TAB_LAST_GOOD_0101, default ON; "0" = exact prior behavior): when a tab refresh fails
    (capacity/memory/wait-timeout/sports-slow 503), serve the last good 200 copy if still strictly
    inside its own price/game/withdrawal time limits instead of 503."""
    return os.environ.get("SCOUT_TAB_LAST_GOOD_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def _fallback_ok(hit, now):
    if not tab_last_good_on() or hit is None or len(hit) < 4 or hit[1] != 200:
        return False
    info = _HARD_END.get(id(hit))
    if not info:
        return False
    end, valid = info[:2]
    if not now < end:
        return False
    if valid is not None:
        try:
            if not valid(now):
                return False
        except Exception:
            return False
    return True


def _store_result(key, status, body, ttl, keep, cost=None, hard=None):
    """(caller holds _RG) Keep one answer; expired answers leave on insert (2026-10-13 audit: they were evicted by count only,
    so up to 20,000 old grade bodies stayed in memory) - a sweep at most every 5 s, never more than RESULTS_MAX kept."""
    now = time.time()
    if now - _SWEPT[0] > 5:
        _SWEPT[0] = now
        for k in [k for k, v in _RESULTS.items() if len(v) > 3 and max(v[3], (_HARD_END.get(id(v)) or (0.0,))[0]) <= now]:
            old_v = _RESULTS.pop(k)
            _RES_BYTES[0] -= _result_size(old_v)
            _HARD_END.pop(id(old_v), None)
        if _HARD_END:
            live_ids = {id(v) for v in _RESULTS.values()}
            for dead in [vid for vid in _HARD_END if vid not in live_ids]:
                _HARD_END.pop(dead, None)
    size = _result_size
    if now - _RES_BYTES[1] > 5:                       # re-count at most every 5 s (other code also removes answers)
        _RES_BYTES[0], _RES_BYTES[1] = sum(size(v) for v in _RESULTS.values()), now
    old = _RESULTS.pop(key, None)
    if old is not None:
        _RES_BYTES[0] -= size(old)
        _HARD_END.pop(id(old), None)
    value = (now - max(0, ttl - keep), status, body, now + keep)
    incoming = size(value) if cost is None else cost
    value += (incoming,)
    while _RESULTS and (len(_RESULTS) >= RESULTS_MAX or _RES_BYTES[0] + incoming > RESULTS_MAX_BYTES):
        room = RESULTS_MAX_BYTES - incoming
        sheet = display = edge = board = None
        board_limit = min(50_000_000, RESULTS_MAX_BYTES // 2, room)
        board_bytes = 0
        edge_limit = min(8_000_000, RESULTS_MAX_BYTES // 12, room)
        edge_bytes = 0
        for victim in _RESULTS:
            if victim == ("ws_slip_cal",):
                # Losing this small calibration rereads several histories and invalidates every sport's picks.
                cal = _RESULTS[victim]
                if (len(cal) >= 4 and cal[1] == 200 and isinstance(cal[2], dict) and now < cal[3]
                        and size(cal) <= min(1_000_000, RESULTS_MAX_BYTES // 20, room)):
                    continue
            elif _current_board(victim, _RESULTS[victim], now, board_limit):
                board = board or victim
                board_bytes += size(_RESULTS[victim])
                if board_bytes > board_limit:
                    victim = board
                    break
                continue
            elif (sheet is None and isinstance(victim, tuple) and victim[:1] == ("ws_market_sheet",)
                  and not (isinstance(key, tuple) and key[:1] == ("ws_market_sheet",))
                  and _current_sheet(_RESULTS[victim], now, room)):
                sheet = victim
                continue
            elif (isinstance(victim, tuple) and victim[:1] == ("ws_team_odds",)
                  and _current_team_display(victim, _RESULTS[victim], now, room)):
                # Otherwise one large board can force every open card back into the full build queue.
                display = display or victim
                continue
            elif (isinstance(victim, tuple) and victim[:1] == ("ws_market_edge",)
                  and not (isinstance(key, tuple) and key[:2] == victim[:2])
                  and _current_edge_display(victim, _RESULTS[victim], now, edge_limit)):
                # Losing this index cannot release the retained body. Share
                # one allowance across sports, dropping the oldest first.
                edge = edge or victim
                edge_bytes += size(_RESULTS[victim])
                if edge_bytes > edge_limit:
                    victim = edge
                    break
                continue
            break
        else:
            victim = board or edge or display or sheet or victim  # calibration, ready sheet and team displays take priority
        popped = _RESULTS.pop(victim)
        _RES_BYTES[0] -= size(popped)
        _HARD_END.pop(id(popped), None)
    # Retain a single oversized response for single-flight waiters, as before; it
    # cannot coexist with other answers and is now visible in the byte accounting.
    _RESULTS[key] = value
    _RES_BYTES[0] += incoming
    _HARD_END.pop(id(value), None)                     # the address may have been an answer that other code removed
    if hard is not None and status == 200 and tab_last_good_on():
        end_ts, valid_fn, *rows = hard if isinstance(hard, tuple) else (hard, None)
        if isinstance(end_ts, (int, float)) and end_ts > now + keep:
            _HARD_END[id(value)] = (float(end_ts), valid_fn, tab_trim.Copy(*rows)) if rows else (float(end_ts), valid_fn)


FAIL_KEEP = 2.0         # a failed computation is handed to everyone asking within this many seconds - never longer
_ADMISSION_BUSY = (503, b'{"error":"temporarily_busy"}')
_REFRESH_SKIPPED = object()  # backs off another optional attempt only, never handed to a reader


def _raise_or_return(failed):
    """memory-1225: an error remembers every function it came through with all their variables, and a variable here that remembers the
    error closes the ring: only Python's cleaner could take it apart, up to an hour later. One small failed read kept the parsed boards
    of everybody who called it, hundreds of MB. So whoever holds an error in a variable lets go of it as he leaves (also below)."""
    try:
        if isinstance(failed, BaseException):
            raise failed
        return failed
    finally:
        failed = None


class SharedWaitTimeout(Exception):
    """shared(..., wait=s): the running computation did not finish within s seconds for this caller (it keeps running)."""


# bugfix-1216: the boards read from the sports service (key[0]). Each was rebuilt every 20 s by the member who asked first, who waited
# for all of it: 5-11 s live on Dec 16 for /api/upgrade/sport-lines, which the page gives up on after 7 s. They are now served for
# this many seconds past their ttl while one background build replaces them. 20 + 60 s stays inside the 120 s after which a slip check
# refuses a board; a line's own price-age, lock and revision checks are unchanged. SCOUT_BOARD_STALE_S=0 = wait as before.
STALE_BOARDS = ("ws_sports", "ws_expansion", "ws_newsports", "ws_period_listings")


LARGE = STALE_BOARDS + ("ws_pickem_ev", "ws_market_sheet", "ws_market_edge", "ws_team_odds", "ws_card_books", "ws_more_props", "ws_books", "ws_books_cut")


def _large(key):
    """An answer that lays tens of MB of rows side by side while it is made (a test request's key starts with "test_ns")."""
    return isinstance(key, tuple) and any(k in LARGE for k in key[:2] if isinstance(k, str))


def _large_kind(key):
    for k in key[:2]:
        if isinstance(k, str) and k in LARGE:
            if k in STALE_BOARDS:
                return "boards"
            return {"ws_market_edge": "edge", "ws_market_sheet": "sheet",
                    "ws_pickem_ev": "ev", "ws_card_books": "cards"}.get(k, "prices")
    return "other"


def _cold_result(key, result, event, reason=None):
    if result[0] == 503 and _large(key):
        if background_turn.discovering():
            if result is _ADMISSION_BUSY:
                background_turn.discovered_busy()
        else:
            background_turn.cold_failure(_large_kind(key), event, admission=result is _ADMISSION_BUSY,
                                         key=key, reason=reason)
    return result


def _team_turn(key, compute, optional):
    """team_turn.Job of a cold team-odds answer, or None: a refresh, a build inside another's turn and smoke tests go the ordinary way."""
    make = getattr(compute, "small_turn", None)
    if (make is None or optional or key[:1] != ("ws_team_odds",) or not background_turn.pressure_on() or background_turn.discovering()
            or getattr(background_turn.LOCAL, "building", False) or smoke_ns.active()):
        return None
    try:
        return make()
    except Exception:                                   # noqa: BLE001 - a display never depends on its short cut
        return None


def _build_shared(key, compute, *, optional=False, failure_event=None):
    """Protect the web process, including cold requests that do not use a warmer.

    A declined refresh is a transient failure, never an empty successful board.
    shared's existing expiry, failure backoff and waiter wake-up all still apply.
    """
    if not _large(key):
        if failure_event is not None:
            failure_event.admitted = True               # this build runs: whoever waits for it needs no slot meanwhile (team_turn.py)
        return compute()
    # A cold team display can join two completed snapshots in a bounded
    # local turn. Misses still need normal admission, as do all refreshes.
    published = None
    if (key in (("ws_team_odds", "cs2"), ("ws_team_odds", "soccer"), ("ws_team_odds", "tennis"),
                ("ws_team_odds", "nba"), ("ws_team_odds", "nfl"))
            and not optional and background_turn.pressure_on()):
        local = getattr(compute, "local_cs2" if key[1] == "cs2" else "local_games", None)
        revision = getattr(compute, "published_inputs", None)
        if local and revision and failure_event is not None:
            published = revision()
        if local and (answer := local()) is not None:
            return answer
    # Budget a complete raw snapshot, pricing and indexing for a large slate.
    # A small sport should not be stuck behind every large sport's reservation.
    big = any(isinstance(k, str) and k in ("nba", "nfl", "nhl", "cfb", "cbb") for k in key[:4])
    reserve = 650 if "ws_market_sheet" in key[:2] else 440 if big or "ws_pickem_ev" in key[:2] else 210
    job = _team_turn(key, compute, optional)
    background_turn.LOCAL.job = job
    try:
        with background_turn.allocation(reserve, optional=optional, kind=_large_kind(key),
                                        failure_event=failure_event, seat=key) as admitted:
            background_turn.LOCAL.job = None
            if admitted and failure_event is not None:
                failure_event.admitted = True
            if admitted and not (job and job.waiting()):
                return compute()
        if job:
            if job.answer is not None:
                return job.answer
            if admitted:
                return job.finish()                     # the slot is back: an input is made elsewhere, only the small join is left
    finally:
        background_turn.LOCAL.job = None
        if job:
            job.close()
    # A leader can finish publishing one of our two inputs while all heavy
    # slots remain occupied. Recheck only that case, once. The tiny join
    # still has to reserve memory and verify both inputs and all deadlines.
    if published is not None and getattr(failure_event, "refused", None) == "capacity":
        updated = revision()
        if updated is not None and updated != published and (answer := local()) is not None:
            return answer
    return _ADMISSION_BUSY


def _board_stale(key):
    if not (isinstance(key, tuple) and key and key[0] in STALE_BOARDS):
        return None
    try:
        return max(0, min(60, int(os.environ.get("SCOUT_BOARD_STALE_S", "60")))) or None
    except ValueError:
        return 60


def _own_listing_source(key):
    """Only the admitted background merge may refresh its own stale source in this turn."""
    if key not in (("ws_period_listings", "nba", "source"), ("ws_period_listings", "nfl", "source")):
        return False
    local = background_turn.LOCAL
    parent = getattr(local, "refresh_key", None)
    return (isinstance(parent, tuple) and len(parent) in (3, 4) and parent[:2] == key[:2]
            and type(parent[2]) is int and (len(parent) == 3 or type(parent[3]) in (int, float))
            and getattr(local, "building", False) and getattr(local, "optional", False)
            and not background_turn.discovering()
            and os.environ.get("SCOUT_LISTING_SOURCE_JOIN_1229", "1").strip().lower() not in ("0", "off", "false", "no"))


def shared(key, compute, ttl=RESULT_TTL, wait=None, stale=None, hard_until=None):
    """Run compute() once per key: callers arriving while it runs wait for that answer, callers
    within `ttl` seconds after get it instantly. compute() returns (status, body_bytes).
    A failure (compute raised, or a status other than 200 / 404) goes to the callers that waited for it and to callers
    within FAIL_KEEP s - they don't each run it again (2026-10-13 audit: 8 waiters waited 1..8 s, and a member crowd
    multiplied the requests to a failing upstream) - and is never kept as a result beyond that.
    wait (edge700-1201, opt-in): a caller that finds the computation already running waits at most this many seconds, then
    raises SharedWaitTimeout; the computation goes on and its answer is kept for the next caller. A member page that gives up
    on a read after 15 s and reads again later otherwise left one parked server thread per abandoned read (a 100 s stall with
    700 members x 4 sports: 10,500 threads). None = wait as before.
    stale (health-5 qa-1210, opt-in): for this many seconds past `ttl` the last 200 answer is served at once while ONE background
    computation replaces it (stale-while-revalidate), so no member waits for a rebuild that only refreshes an answer it already has
    (book-lines: a 0.5 KB answer took 8-12 s whenever its 30 s window ran out). A failed refresh keeps the last answer until the
    stale window ends (transient-failure rule); after it, callers wait for a computation as before. None = no stale serving.
    A request in the smoke-test namespace gets its own key for a build that appends to a production log (smoke_ns.LOGGED_KEYS)."""
    stale = _board_stale(key) if stale is None else stale
    original = key
    key = smoke_ns.shared_key(key)
    now = time.time()
    bg = served = None
    with _RG:
        hit = _RESULTS.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1], hit[2]
        if stale and hit and hit[1] == 200 and len(hit) > 3 and now < hit[3]:
            served = (hit[1], hit[2])                   # inside the stale window: answer now, refresh behind it (one at a time)
            fail = _RESULTS.get(("!fail", key))        # a refresh that just failed is not retried for FAIL_KEEP s
            if key not in _INFLIGHT and not (fail and now < fail[3]):
                bg = _INFLIGHT[key] = threading.Event()
        else:
            fail = _RESULTS.get(("!fail", key))        # kept next to the answers (same store, same sweep, same limit)
            failed = fail[1] if fail and now < fail[3] else None
            if failed is _REFRESH_SKIPPED:
                # Avoid repeating an unsuccessful discovery pass, but a member
                # opening that sport gets a real turn even during this cooldown.
                if background_turn.discovering():
                    background_turn.discovered_busy()
                    return _ADMISSION_BUSY
                failed = None
            if failed is None:
                ev = _INFLIGHT.get(key)
                leader = ev is None
                if leader:
                    ev = _INFLIGHT[key] = threading.Event()
    fallback = hit if (hard_until is not None and not background_turn.discovering() and _fallback_ok(hit, now)) else None
    if served is not None:
        # A stale board's refresh runs on another thread. Discovery cannot
        # know yet whether it will finish, fail or yield a slot to a reader.
        # Keep the ordinary stale response and its original deadline, but
        # don't use it as proof of an empty tab or wait on it in a pack scan.
        if background_turn.discovering() and _large(key) and _large_kind(key) == "boards":
            background_turn.discovered_busy(stale_until=hit[3])
        if bg is not None:
            # We won this exact source event. A second background thread
            # would wait behind its own merge and publish one poll too late.
            if _own_listing_source(key):
                try:
                    fresh = _lead_quietly(key, compute, ttl, bg, stale, nested=True, hard_until=hard_until)
                    return fresh if fresh[0] in (200, 404) or time.time() >= hit[3] else served
                finally:
                    bg = hit = served = None
            ctx = contextvars.copy_context()           # the request's smoke namespace travels with its refresh
            try:
                refresh = _discover_quietly if background_turn.discovering() else _lead_quietly
                threading.Thread(target=ctx.run, args=(refresh, key, compute, ttl, bg, stale),
                                 kwargs={"hard_until": hard_until} if hard_until is not None else {},
                                 name="shared-refresh", daemon=True).start()
            except BaseException:                       # rel-1210b review: no thread (e.g. "can't start new thread" under load)
                with _RG:                               # -> give the key back, or no refresh ever starts and callers past the
                    if _INFLIGHT.get(key) is bg:        # stale window wait on an event nobody sets; the stale answer stands
                        _INFLIGHT.pop(key, None)
                bg.failed = None
                bg.set()
        return served
    if failed is not None:
        last = _fallback_body(fallback, time.time())
        if last is not None:
            return 200, last
        try:
            return _cold_result(key, _raise_or_return(failed), "cached_503", fail[2])
        finally:
            failed = fail = None                        # see _raise_or_return
    if not leader:
        # A first primary may have started just after the tab checked for it.
        # Recheck the actual event in the route instead of waiting behind it.
        if not hit and background_turn.hint_primary(key, _INFLIGHT, joining=True) and not ev.is_set():
            background_turn.discovered_busy()
            return _ADMISSION_BUSY
        if getattr(ev, "admitted", False) or background_turn.slots_busy():
            with background_turn.wait_turn():
                done = ev.wait(900 if wait is None else wait)
        else:
            done = ev.wait(900 if wait is None else wait)
        if not done:
            if wait is not None:
                last = _fallback_body(fallback, time.time())
                if last is not None:
                    return 200, last
                if _large(key):
                    background_turn.cold_failure(_large_kind(key), "wait_timeouts", key=key)
                raise SharedWaitTimeout(key)            # this caller gives up; the leader keeps the key and stores its answer
            return shared(original, compute, ttl, stale=stale, hard_until=hard_until)   # still running after 15 min: wait for it again
        failed = getattr(ev, "failed", None)            # the leader's failure, handed to everyone who waited for it
        if failed is not None:
            last = _fallback_body(fallback, time.time())
            if last is not None:
                return 200, last
            try:
                return _cold_result(key, _raise_or_return(failed), "joined_503", getattr(ev, "refused", None))
            finally:
                failed = ev = None
        with _RG:
            hit = _RESULTS.get(key)
        # A best-effort warmer may have declined the work. Its old
        # cache entry is not evidence that this caller's refresh succeeded.
        if hit and (not getattr(ev, "retry", False) or
                    (len(hit) > 3 and time.time() < min(hit[3], hit[0] + ttl))):
            return hit[1], hit[2]
        return shared(original, compute, ttl, wait, stale, hard_until=hard_until)
    try:
        if _large(key) and background_turn.discovering():
            result = _lead(key, compute, ttl, ev, stale, optional=True, hard_until=hard_until)
            skipped = getattr(ev, "hint_skip", None)
            if result is _ADMISSION_BUSY and not hit and skipped is not None:
                result = _retry_first_hint(key, compute, ttl, stale, skipped, hard_until=hard_until)
            if result is _ADMISSION_BUSY:
                background_turn.discovered_busy()
            return result
        result = _lead(key, compute, ttl, ev, stale, hard_until=hard_until)
        last = _fallback_body(fallback, time.time()) if result[0] == 503 else None
        if last is not None:
            return 200, last
        return _cold_result(key, result, "leader_503", getattr(ev, "refused", None))
    except Exception:
        last = _fallback_body(fallback, time.time())
        if last is not None:
            return 200, last
        raise
    finally:
        ev = fail = None


def _retry_first_hint(key, compute, ttl, stale, skipped, *, hard_until=None):
    # The original leader has already released its event. A member can start
    # immediately. Use their completed result, or leave their live build alone.
    room = background_turn.hint_room(key, _INFLIGHT)
    try:
        with _RG:
            now = time.time()
            hit = _RESULTS.get(key)
            if hit and len(hit) > 3 and now < min(hit[3], hit[0] + ttl):
                return hit[1], hit[2]
            fail = _RESULTS.get(("!fail", key))
            if fail and now < fail[3] and fail[1] is not _REFRESH_SKIPPED:
                return _raise_or_return(fail[1])
            if not room or hit or key in _INFLIGHT or fail is not skipped or now >= skipped[3]:
                return _ADMISSION_BUSY
            ev = _INFLIGHT[key] = threading.Event()
        # One try under the original optional limits. No new waiter or retry loop.
        return _lead(key, compute, ttl, ev, stale, optional=True, hard_until=hard_until)
    finally:
        ev = fail = None


def _lead(key, compute, ttl, ev, stale=None, *, optional=False, hard_until=None):
    """The one computation of `key` (shared's leader, or a stale-while-revalidate refresh): store a 200 / 404 answer for ttl
    (+ the stale window), hand a failure to the waiters and keep it FAIL_KEEP s, then wake everyone waiting on ev."""
    failed = None
    failure_until = None
    try:
        # The event owns the original exception for waiters. Its traceback
        # retains _build_shared and the admission context, so neither can
        # own the event in return. _lead keeps it alive through ev.set().
        out = _build_shared(key, compute, optional=optional, failure_event=weakref.proxy(ev))
        status, body = out[0], out[1]
        asked = out[2] if len(out) > 2 and out[2] else None
        keep = asked or ttl + (stale or 0)              # a result may ask to be reused for less time (outage grades): no stale window
        if status in (200, 404):
            cost = _result_size((0, status, body, 0))     # sizing a parsed document must not hold the global cache lock
            hard = None
            if status == 200 and hard_until is not None and tab_last_good_on():
                try:
                    hard = hard_until(body, time.time())
                except Exception:
                    hard = None
            with _RG:
                if (len(out) == 4 and isinstance(key, tuple) and
                        (key[:1] == ("ws_market_sheet",) or key[:2] == ("test_ns", "ws_market_sheet"))):
                    # Market tools alone can prepare a first filtered view after
                    # pricing. Charge that time to BOTH the slip and page clocks.
                    elapsed = max(0., time.time() - out[3])
                    if elapsed >= min(ttl, keep):
                        failed = (503, b'{"error":"sheet_expired"}')
                        return failed
                    ttl, keep = max(ttl, keep), keep - elapsed
                _store_result(key, status, body, ttl, keep, cost=cost, hard=hard)
        else:
            if out is _ADMISSION_BUSY:
                failed = _REFRESH_SKIPPED if optional else out
                return out
            failed = (status, body)
            if (status == 503 and isinstance(key, tuple) and
                    (key[:1] == ("ws_more_props",) or key[:2] == ("test_ns", "ws_more_props"))):
                failure_until = asked  # absolute time for this 503 only, never a successful result TTL
        return status, body
    except BaseException as e:
        failed = e
        raise
    finally:
        with _RG:
            _INFLIGHT.pop(key, None)
            if failed is not None:                      # bounds retries of a failing upstream to one per key per FAIL_KEEP s
                # Only the two denial labels travel with the existing short backoff.
                # Keep the identical failure object, expiry and original memory charge.
                reason = getattr(ev, "refused", None) if failed is _ADMISSION_BUSY else None
                # For a known price attachment hold, do not keep a late
                # reader's 503 past the original source retry deadline.
                backoff = FAIL_KEEP
                if type(failure_until) in (float, int) and failure_until > 0:
                    backoff = min(backoff, max(0., failure_until - time.time()))
                _store_result(("!fail", key), failed, reason, backoff, backoff,
                              cost=_result_size((0, failed, None, 0)))
                if failed is _REFRESH_SKIPPED and getattr(ev, "hint_capacity", False):
                    ev.hint_skip = _RESULTS.get(("!fail", key))
            else:
                _RESULTS.pop(("!fail", key), None)
        if failed is _REFRESH_SKIPPED:
            ev.retry = True       # recheck the actual TTL, as for a deferred warmer
            failed = None
        ev.failed = failed
        ev.set()
        failed = ev = None


def _discover_quietly(key, compute, ttl, ev, stale, *, hard_until=None):
    # A new thread has its own admission state. An optional inventory
    # refresh must still leave the last slot for a foreground board.
    try:
        with background_turn.discovery():
            _lead_quietly(key, compute, ttl, ev, stale, **({} if hard_until is None else {"hard_until": hard_until}))
    finally:
        # The failed refresh frame also points back to this caller.
        ev = None


def _lead_quietly(key, compute, ttl, ev, stale, *, nested=False, hard_until=None):
    """A background refresh: its failure is logged once and handed to any waiter; the last answer stays for the stale window.
    mem-1224: the large ones take turns (background_turn.refresh); their readers already hold the last answer."""
    try:
        if nested:
            return _lead(key, compute, ttl, ev, stale, optional=True, hard_until=hard_until)
        if _large(key):
            with background_turn.refresh() as own:
                background_turn.LOCAL.refresh_key = key if own else None
                try:
                    _lead(key, compute, ttl, ev, stale, optional=True, hard_until=hard_until)
                finally:
                    background_turn.LOCAL.refresh_key = None
        else:
            _lead(key, compute, ttl, ev, stale, hard_until=hard_until)
    except Exception as e:                              # noqa: BLE001 - never an unhandled thread exception
        sys.stderr.write(f"  shared refresh {str(key)[:80]}: {type(e).__name__}: {str(e)[:200]}\n")
        if nested:
            return 503, b""
    finally:
        ev = None


def shared_refresh(key, compute, ttl, after):
    """ab-warm-1210 (background warm, never a member request): compute this shared answer again once it is `after` s old (before it
    expires at `ttl`) or when none is kept, and store it exactly as shared(key, compute, ttl) stores it - same key, same ttl, same
    shorter keep a result may ask for - so the next caller reads the new copy instead of paying the compute. One computation per key:
    nothing is done while one runs (a caller arriving then waits for this one, as for any leader). A failure stores nothing and is
    handed to nobody: the kept answer stays (transient failures never change what members see). -> True when an answer was stored."""
    key = smoke_ns.shared_key(key)
    with _RG:
        hit = _RESULTS.get(key)
        if (hit and time.time() - hit[0] < after) or key in _INFLIGHT:
            return False
        ev = _INFLIGHT[key] = threading.Event()
    stored = False
    try:
        out = _build_shared(key, compute, optional=True)
        status, body = out[0], out[1]
        keep = out[2] if len(out) > 2 and out[2] else ttl
        if status in (200, 404):
            cost = _result_size((0, status, body, 0))
            with _RG:
                _store_result(key, status, body, ttl, keep, cost=cost)
                _RESULTS.pop(("!fail", key), None)
            stored = True
    except Exception:                                   # noqa: BLE001 - the kept answer stays; the next pass tries again
        traceback.print_exc()
    finally:
        with _RG:
            _INFLIGHT.pop(key, None)
        ev.failed = None
        ev.retry = not stored
        ev.set()
    return stored


# ---- member responses: gzip + ETag made ONCE per shared body (2026-10-21 QoL item 5). The board, the LoL board, the
# moneylines and the pages went uncompressed with no-store to every member; now each distinct body is hashed and
# compressed once (700 members asking for the same body share that work), the compressed copy is kept in the result store
# (it counts toward RESULTS_MAX_BYTES and leaves with the same sweep), and a member whose browser already holds the body
# gets "304 Not Modified" with no body. Bodies are never changed - only how they travel.
GZIP_MIN = 1024                                       # smaller bodies go as they are
MEMBER_CACHE = "private, no-cache"                    # the browser keeps a private copy and must re-check it every time
_ENC_LOCKS, _ENC_GUARD = {}, threading.Lock()

# Content-Security-Policy behind SCOUT_CSP (unset / "0" = no header at all, "report" = Content-Security-Policy-Report-Only,
# "1" = enforced), read per response so a Render env change applies without a deploy (audit 2026-10-26 P2: CSP with explicit
# frame-ancestors for Whop). The pages carry inline <script> / <style> and style attributes, Google Fonts, ESPN images and,
# in SPORTS_API_MODE=service, the sports API origin, so the policy keeps those. Whop frames the member pages: they stay
# frameable through frame-ancestors (SCOUT_FRAME_ANCESTORS, a space / comma list; default below) - never an X-Frame-Options
# header. SCOUT_HSTS=1 adds Strict-Transport-Security (Render terminates TLS at its edge and does not add the header for
# the app). Bodies never change; flags off = the exact headers of before.
CSP_MODES = {"1": "Content-Security-Policy", "true": "Content-Security-Policy", "on": "Content-Security-Policy",
             "yes": "Content-Security-Policy", "report": "Content-Security-Policy-Report-Only"}
CSP_FRAME_ANCESTORS_DEFAULT = "'self' https://whop.com https://*.whop.com"
CSP_POLICY_DEFAULT = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                      "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                      "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: https:; "
                      "object-src 'none'; base-uri 'self'; form-action 'self'")


def _csp_list(value, default=""):
    """A space / comma separated env value as one space-joined header token list (newlines can never reach a header)."""
    items = (value or "").replace(",", " ").split()
    return " ".join(items) if items else default


def csp_headers(env=None):
    """-> [(header, value), ...] the SCOUT_CSP / SCOUT_HSTS switches ask for; [] with both off."""
    env = os.environ if env is None else env
    out = []
    name = CSP_MODES.get((env.get("SCOUT_CSP") or "").strip().lower())
    if name:
        custom = _csp_list(env.get("SCOUT_CSP_POLICY"))      # the owner's own policy is used as written
        policy = custom or CSP_POLICY_DEFAULT
        if not custom:                                       # default policy: the browser talks to self + the sports API
            connect = ["'self'"]
            api = (env.get("SPORTS_API_BASE") or "").strip().rstrip("/")
            if api.startswith("https://"):
                connect.append(api)
            extra = _csp_list(env.get("SCOUT_CSP_CONNECT"))
            if extra:
                connect.append(extra)
            if (env.get("SCOUT_WHOP_PIXEL") or "1").strip().lower() not in ("0", "false", "off", "no"):
                connect.append("https://t.whop.tw")          # the landing's Whop Pixel (landing_v3.WHOP_PIXEL) loads and reports there
                policy = policy.replace("script-src 'self' 'unsafe-inline'", "script-src 'self' 'unsafe-inline' https://t.whop.tw", 1)
            policy += "; connect-src " + " ".join(connect)
        if "frame-ancestors" not in policy:
            policy += "; frame-ancestors " + _csp_list(env.get("SCOUT_FRAME_ANCESTORS"), CSP_FRAME_ANCESTORS_DEFAULT)
        report = _csp_list(env.get("SCOUT_CSP_REPORT_URI"))
        if report and "report-uri" not in policy:
            policy += "; report-uri " + report
        out.append((name, policy))
    if (env.get("SCOUT_HSTS") or "").strip().lower() in ("1", "true", "on", "yes"):
        age = (env.get("SCOUT_HSTS_MAX_AGE") or "").strip()
        out.append(("Strict-Transport-Security", "max-age=" + (age if age.isdigit() else "31536000")))
    return out


try:                                                  # speed-1217: the same bodies a third smaller (a 22-bit window sees the whole board;
    import brotli                                     # gzip's 32 KB window cannot). Not installed = gzip, as before
except ImportError:
    brotli = None
BROTLI_FAST_Q, BROTLI_PAGE_Q = 5, 9                   # boards and other JSON (rebuilt often) / scripts and styles (made once a deploy)
BROTLI_MAX = 64 * 1024 * 1024


def fast_pages_on():
    """SCOUT_FAST_PAGES (default on): brotli copies of the shared bodies, the member page's early reads and the board's cheap
    repaint. "0" = the exact headers, page bytes and paints of before. Read per response."""
    return os.environ.get("SCOUT_FAST_PAGES", "1").strip().lower() not in ("0", "false", "off", "no")


def accepts_brotli(header):
    """True when Accept-Encoding names br (q=0 refuses it; "*" alone is not enough)."""
    for part in (header or "").lower().split(","):
        name, _, params = part.strip().partition(";")
        if name.strip() == "br":
            q = re.search(r"q\s*=\s*([0-9.]+)", params)
            try:
                return not q or float(q.group(1)) > 0
            except ValueError:
                return False
    return False


def compress_br(body, ctype):
    """(etag, brotli bytes or None) of a body, kept by nobody here: workspace_ready holds the copy it serves. The same ETag and the same
    compressed bytes as encoded_br."""
    etag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
    if brotli is None or not GZIP_MIN <= len(body) <= BROTLI_MAX:
        return etag, None
    return etag, brotli.compress(body, quality=BROTLI_FAST_Q if str(ctype).startswith("application/json") else BROTLI_PAGE_Q) or None


def encoded_br(key, body, ctype, keep=60):
    """(etag, brotli bytes or None): encoded()'s twin, one compression per body object under `key` (single flight), in the same
    store and byte budget. The ETag is the same one encoded() makes, so a browser moves between the copies freely."""
    ek = ("!br", key)
    with _RG:
        hit = _RESULTS.get(ek)
        if hit and hit[1][0] is body:
            return hit[1][1], hit[2] or None
    with _ENC_GUARD:
        if len(_ENC_LOCKS) > 1000:
            _ENC_LOCKS.clear()
        lk = _ENC_LOCKS.setdefault(ek, threading.Lock())
    with lk:
        with _RG:
            hit = _RESULTS.get(ek)
            if hit and hit[1][0] is body:
                return hit[1][1], hit[2] or None
        etag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
        q = BROTLI_FAST_Q if str(ctype).startswith("application/json") else BROTLI_PAGE_Q
        br = brotli.compress(body, quality=q) if GZIP_MIN <= len(body) <= BROTLI_MAX else b""
        with _RG:
            _store_result(ek, (body, etag), br, keep, keep)
    return etag, br or None


def encoded(key, body, keep=60):
    """(etag, gzip bytes or None) for `body` - computed once per body object under `key` (single flight: callers arriving
    while it is compressed wait for that copy). A different body under the same key (the next board build) replaces it."""
    ek = ("!enc", key)
    with _RG:
        hit = _RESULTS.get(ek)
        if hit and hit[1][0] is body:
            return hit[1][1], hit[2] or None
    with _ENC_GUARD:
        if len(_ENC_LOCKS) > 1000:                    # keys are a small fixed set; never grows without bound
            _ENC_LOCKS.clear()
        lk = _ENC_LOCKS.setdefault(key, threading.Lock())
    with lk:
        with _RG:
            hit = _RESULTS.get(ek)
            if hit and hit[1][0] is body:
                return hit[1][1], hit[2] or None
        etag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
        gz = gzip.compress(body, 6, mtime=0) if len(body) >= GZIP_MIN else b""
        with _RG:
            _store_result(ek, (body, etag), gz, keep, keep)
    return etag, gz or None


GZIP_SEND_LEVEL = 5
GZIP_SEND_MAX = 64 * 1024 * 1024                      # larger bodies go as they are (one compression must stay cheap)
_GZIP_TYPES = ("application/json", "text/", "application/javascript", "image/svg+xml", "application/xml")


GZIP_BIG = 256 * 1024                                 # bodies above this compress in one of GZIP_BIG_SLOTS slots at a time
GZIP_BIG_SLOTS = threading.BoundedSemaphore(2)
GZIP_STATS = {"compressed": 0, "big_raw": 0}


def gzip_send(data):
    """The gzip copy of an uncached body, or None: a big body (> GZIP_BIG) takes one of two slots and, when none frees within
    50 ms, goes uncompressed - 700 members never queue behind compression."""
    if len(data) <= GZIP_BIG:
        GZIP_STATS["compressed"] += 1
        return gzip.compress(data, GZIP_SEND_LEVEL, mtime=0)
    if not GZIP_BIG_SLOTS.acquire(timeout=0.05):
        GZIP_STATS["big_raw"] += 1
        return None
    try:
        GZIP_STATS["compressed"] += 1
        return gzip.compress(data, GZIP_SEND_LEVEL, mtime=0)
    finally:
        GZIP_BIG_SLOTS.release()


def vary_with(current, name):
    """`current` Vary value with `name` added once (case-insensitive); other values (Origin, ...) kept in order."""
    parts = [p.strip() for p in str(current or "").split(",") if p.strip()]
    if not any(p.lower() == name.lower() for p in parts):
        parts.append(name)
    return ", ".join(parts)


def wants_gzip(data, ctype, headers, accept):
    """send() compresses a 200 body here only when nothing upstream did: no Content-Encoding already set (send_shared and the
    workspace's private answers carry their own once-made gzip copy - never encoded twice), a compressible type, 1 KB..64 MB,
    and the client accepts gzip. Bodies never change - only how they travel."""
    if any(str(k).lower() == "content-encoding" for k in headers) or not isinstance(data, (bytes, bytearray)):
        return False
    if not (GZIP_MIN <= len(data) <= GZIP_SEND_MAX):
        return False
    if not str(ctype or "").lower().startswith(_GZIP_TYPES):
        return False
    return accepts_gzip(accept)


def accepts_gzip(header):
    """True when Accept-Encoding allows gzip (q=0 refuses it)."""
    for part in (header or "").lower().split(","):
        name, _, params = part.strip().partition(";")
        if name.strip() in ("gzip", "*"):
            q = re.search(r"q\s*=\s*([0-9.]+)", params)
            try:
                return not q or float(q.group(1)) > 0
            except ValueError:
                return False
    return False


def etag_matches(header, etag):
    """If-None-Match holds this body's tag (plain or gzip copy; a proxy may have weakened it to W/"...")."""
    if not header:
        return False
    for t in header.split(","):
        t = t.strip()
        if t == "*":
            return True
        if t.startswith("W/"):
            t = t[2:]
        if t.endswith(('-gz"', '-br"')):
            t = t[:-4] + '"'
        if t == etag:
            return True
    return False


PLAUSIBLE_MAX = {"kills": {"1": 50, "12": 90, "123": 130}, "hs": {"1": 35, "12": 60, "123": 90}}   # line sanity (see /api/grade)
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN")   # set on Railway; no token = admin page disabled

PRELOAD_STATUS = {"enabled": PRELOAD, "players_ready": 0, "last_pass": None, "current": None, "errors": 0}


STORAGE = {"last_cleanup": None, "freed_mb": 0.0}


# ---------------------------------------------------------------- Underdog board (graded in the background)
BOARD = {}              # Underdog line id -> board row + its grade summary
BOARD_WORKERS = 3       # lines graded side by side (one at a time left most of the board ungraded for hours)
BOARD_EVERY = 15 * 60   # re-grade a line at most this often (members' grades are cached anyway)
BOARD_TTL = 5           # /api/board: one answer per platform shared by every member for 5 s
HLTV_RETRY = 90         # a line graded while the HLTV database was unreachable is tried again this soon

FEED_GRADE_MAX_S = 2 * 3600   # audit 2026-11-05 B1: a platform whose last good read is older than this is not graded as current (its
                              # lines keep their last grade; the workspace hides them as stale); a feed blip shorter than this changes nothing


def feed_age_s(fb, now=None):
    """Seconds since this platform feed's last good read ({"at": epoch or ISO}), or None when it has never been read."""
    at = (fb or {}).get("at")
    if isinstance(at, str):
        try:
            t = datetime.fromisoformat(at.replace("Z", "+00:00"))
            at = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
        except ValueError:
            return None
    if not isinstance(at, (int, float)) or at <= 0:
        return None
    return max(0.0, (time.time() if now is None else now) - float(at))


def feed_current(fb, now=None):
    """True while this feed's last good read is recent enough to grade its lines as current."""
    a = feed_age_s(fb, now)
    return a is not None and a <= FEED_GRADE_MAX_S


def _hltv_status(public=False):
    try:
        import hltv
        if public:
            return hltv.public_status()
        out = hltv.status()
        try:      # 2026-10-13: the performance model's pinned input revision (N0), its counts and last load error
            import perf_live
            out = dict(out, perf_input=perf_live.input_status())
        except Exception as e:  # noqa: BLE001
            out = dict(out, perf_input={"error": type(e).__name__})
        return out
    except Exception as e:
        return {"error": str(e)[:80]}


def hltv_required(env=None):
    """The member deployment (REQUIRE_WHOP set, like allowed()): there the HLTV database is part of the service - a missing
    DSN is an outage, never a reason to grade the whole board on the old pipeline. Locally (no REQUIRE_WHOP) it is not."""
    return bool((os.environ if env is None else env).get("REQUIRE_WHOP"))


def perf_transient(g):
    """True when this grade fell back to the old pipeline only because the HLTV database was unreachable (cs2_scout._perf_input
    marks that in the grade's projection_source; grader output itself is unchanged). 2026-10-13 audit: on the member
    deployment a missing database ('HLTV database not configured') counts too - it silently regraded the board on the old
    pipeline and logged it as live."""
    ps = str((g or {}).get("projection_source") or "")
    return "HLTV database unreachable" in ps or ("HLTV database not configured" in ps and hltv_required()) or model_hold(g)


def _hltv_unreachable(g):
    ps = str((g or {}).get("projection_source") or "")
    return "HLTV database unreachable" in ps or ("HLTV database not configured" in ps and hltv_required())


def model_hold(g):
    """A grade HELD because the live projection is unavailable for a non-network reason (never an HLTV blip - that is
    perf_transient's own case), behind switches (cs2_holds.py, audit 2026-11-28): a perf-cm2 grade while the cm-2 tables
    are past CM2_MAX_AGE_H (unset = no limit), or an old-pipeline grade made because the performance model failed
    non-transiently (CS2_NO_LEGACY, ON by default since 2026-12-20; =0 rolls back)."""
    import cs2_holds
    ps = str((g or {}).get("projection_source") or "")
    if _hltv_unreachable(g):
        return False
    if ps.startswith("legacy"):
        return cs2_holds.no_legacy()
    return cs2_holds.cm2_stale(g)


def odds_transient(g):
    """True when Thunderpick HAS an event for this match but no current quote (stale / cooldown / reader error) and the grade
    used the fallback odds (market_odds marks the selection transient; the grade carries g['odds_transient']). Owner
    2026-10-13: an odds blip is treated like an HLTV blip - the board keeps the line's last grade, nothing is logged."""
    return bool((g or {}).get("odds_transient"))


def grade_transient(g):
    """A grade the board never stores and the pick log never records as a live forecast: HLTV or odds blip."""
    return perf_transient(g) or odds_transient(g)


def _transient_causes(g):
    if model_hold(g):                     # audit 2026-11-28 switches (default off): its own cause, never 'HLTV unreachable'
        return ["model"] + (["odds"] if odds_transient(g) else [])
    return [c for c, on in (("hltv", perf_transient(g)), ("odds", odds_transient(g))) if on]


HLTV_MAX_RETRIES = 20   # a line kept this often (~30 min) while its model stays 'unreachable' drops to a hidden placeholder on the
                        # regular cycle (a slow query, not an outage) - an old-pipeline grade still never goes on the board for it


def outage_placeholder(old, r, now=None, g=None):
    """A line whose grade could not use the HLTV database (or Thunderpick's quote - g carries the cause) and that has no
    earlier grade of this line to keep: not shown (no side), tried again in HLTV_RETRY s; after HLTV_MAX_RETRIES it stays
    hidden but on the regular BOARD_EVERY cycle (a slow query, not an outage - still never an old-pipeline grade on the board)."""
    old = old or {}
    n = (old.get("hltv_retries") or 0) + 1
    now = now or time.time()
    odds = g is not None and odds_transient(g) and not perf_transient(g)
    why = ("Thunderpick lists this match but has no current quote" + (f" ({_member_text(g.get('odds_transient_reason'))})"
                                                                      if g.get("odds_transient_reason") else "") if odds
           else "Live projection unavailable" if g is not None and model_hold(g)       # audit 2026-11-28 switches (off)
           else "HLTV database unreachable")
    return {"at": now - BOARD_EVERY + HLTV_RETRY if n <= HLTV_MAX_RETRIES else now, "state": "RETRY", "reason": why + " - graded again shortly",
            "graded_line": r.get("line"), "hltv_retries": n, "hltv_retry": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "retry_cause": "odds" if odds else "hltv"}


def side_opened(g, r):
    """The feed now offers the Under this board grade was made without (audit 55): the grade (Lean 0U 'only Over is
    offered') is for another set of sides than the card's, so it is regraded at once and never shown or kept meanwhile.
    Only the Under is a grading input (less_available); a side that was withdrawn is labelled by side_unavailable."""
    gs = (g or {}).get("graded_sides") or {}
    return "under" in gs and gs["under"] is not True and (r or {}).get("under_available") is True


def keep_last_hltv_grade(old, g, r=None, now=None):
    """The HLTV database was unreachable for this grade (g['perf_transient']) - or Thunderpick had no current quote
    (odds_transient): the board keeps the last grade of the line instead of showing an old-pipeline / fallback-odds grade
    next to the other grades of the same player (2026-10-11 saadzin: Under 30.5 on the Underdog board, Over 29.5 on
    PrizePicks and in Match players, ten minutes apart). Returns the row to keep (due again in HLTV_RETRY seconds) or None
    when the new grade should be stored."""
    if not grade_transient(g) or not old or not old.get("grade"):
        return None
    if r is not None and old.get("graded_line") is not None and float(old["graded_line"]) != float(r.get("line") or -1):
        return None                                   # the line moved: the old grade is for another line
    if r is not None and side_opened(old, r):
        return None                                   # graded without the Under the feed now offers: another grade
    if (old.get("hltv_retries") or 0) >= HLTV_MAX_RETRIES:
        return None
    now = now or time.time()
    return dict(old, at=now - BOARD_EVERY + HLTV_RETRY, hltv_retry=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                hltv_retries=(old.get("hltv_retries") or 0) + 1,
                retry_cause="odds" if odds_transient(g) and not perf_transient(g) else "hltv")
BOARD_FILE = DATA_DIR / ".cache" / "board.json"


def _grader_version():
    """Changes whenever the grading formula (grader.py) changes: saved board grades from an older
    formula are dropped on startup instead of being shown."""
    import hashlib
    # 2026-10-10: the full model version (every file that moves a grade, picklog.MODEL_VERSION) - the old hash covered
    # grader.py + perf.py only, so a cs2_scout.py / perf_live.py fix kept the old grades until each line was 15 min old
    return picklog.MODEL_VERSION


_BOARD_SAVE = threading.Lock()


def _board_save():
    with _BOARD_SAVE:
        _board_save_locked()


def _board_save_locked():
    try:
        tmp = BOARD_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": _grader_version(), "rows": BOARD}, default=str), encoding="utf-8")
        os.replace(tmp, BOARD_FILE)
    except Exception:
        pass


def _board_load():
    try:
        saved = json.loads(BOARD_FILE.read_text(encoding="utf-8"))
        rows = saved.get("rows") or {}
        now = datetime.now(timezone.utc)
        for k in [k for k, v in rows.items() if _started(v.get("match_start"), now)]:
            del rows[k]                               # its match started while the server was down: never shown again
        for v in rows.values():
            # grading changed: keep showing the last grades (never an empty board) but regrade every line made by
            # another model version first thing - "at" 0 puts them at the front of the queue
            if saved.get("version") != _grader_version() or v.get("graded_model") != picklog.MODEL_VERSION:
                v["at"] = 0
                if str(v.get("source") or "").startswith("older model"):
                    # an old-pipeline grade from another version (an outage artefact before 2026-10-11) is not shown again:
                    # it waits hidden and is regraded first
                    v.pop("side", None)
                    v["state"] = "RETRY"
        BOARD.update(rows)
    except Exception:
        pass


def _started(start, now=None):
    t = comparison._ts(start)
    return bool(t and t.tzinfo and t <= (now or datetime.now(timezone.utc)))


def _feed_known(fb, book):
    """This pass's read of one platform's feed is real data (rows, or an answered empty board) - not a failed / not yet
    loaded read, which must never drop the board's kept grades."""
    if fb.get("rows"):
        return True
    if book == "prizepicks":
        return fb.get("state") in ("ok", "empty")
    return not fb.get("error") and bool(fb.get("at"))


def prune_board(feeds, now=None):
    """2026-10-13 audit: BOARD was never pruned (only HLTV-retry rows were) and past 5,000 entries the whole board - current
    lines and kept HLTV grades included - was cleared, so the Prop Board showed 0 lines. Now each pass drops exactly the
    entries whose line left its platform's feed or whose match started; a platform whose read failed keeps its entries.
    feeds = {book: that pass's underdog.board() / prizepicks.board()}. Returns how many were dropped."""
    now_ = now or datetime.now(timezone.utc)
    live, known = set(), set()
    for book, fb in feeds.items():
        if _feed_known(fb or {}, book):
            known.add(book)
        # each platform's own listed start locks its own line, compared as times (2026-10-18: as text, a start written with
        # another UTC offset compared wrong - the 2026-10-13 audit fixed the same in _before_start)
        live |= {r["id"] for r in (fb or {}).get("rows") or [] if not _started(r.get("start"), now_)}
    drop = [k for k in list(BOARD) if k not in live and ("prizepicks" if str(k).startswith("pp:") else "underdog") in known]
    changed = set()
    for k in drop:
        if (BOARD.pop(k, None) or {}).get("side"):
            changed.add("prizepicks" if str(k).startswith("pp:") else "underdog")
    for book in changed:
        _GB_READY[book] = object()
    return len(drop)


def _board_l10(rf, r):
    """Last-10 numbers in the line's own maps: Map 1 lines use his map-1 values, Maps 1-3 his maps 1-3 totals of series
    where map 3 was played (records.py), Maps 1-2 as before."""
    sc = r.get("scope") or "12"
    if (rf.get("matches") or 0) < 3:                 # 1-2 matches is not a record (one OT map read as "avg 39")
        return {"l10_over": None, "l10_n": None, "l10_avg": None}
    if sc in ("12", "123"):
        return {"l10_over": rf.get("overs"), "l10_n": rf.get("decided", rf.get("matches")), "l10_push": rf.get("pushes") or 0,
                "l10_avg": rf.get("avg_total")}
    if sc == "1":                                    # recent_form_map1: one value per match (BO1s included)
        v = [s["values"][0] for s in (rf.get("series") or []) if s.get("values") and s["values"][0] is not None]
        return {"l10_over": sum(x > r["line"] for x in v) if v else None, "l10_n": sum(x != r["line"] for x in v) or None,
                "l10_push": sum(x == r["line"] for x in v), "l10_avg": round(sum(v) / len(v), 1) if v else None}
    return {"l10_over": None, "l10_n": None, "l10_avg": None}


def ud_id_map(rows=None):
    """Underdog player id -> our BO3.gg player id, learnt from board grades (the board grade resolved that exact
    Underdog line to one player). A Underdog id seen with two different players is dropped (ambiguous)."""
    out, bad = {}, set()
    for r in rows if rows is not None else underdog.board()["rows"]:
        g = BOARD.get(r.get("id")) or {}
        u, p = r.get("ud_player_id"), g.get("player_id")
        if u is None or p is None or u in bad:
            continue
        if out.get(u, p) != p:
            bad.add(u); out.pop(u, None); continue
        out[u] = p
    return out


def _slug_mid(slug):
    """The canonical id an HLTV-fallback match slug ("hltv-2399657") names ("hltv:2399657"); None for any other slug."""
    m = re.fullmatch(r"hltv-(\d+)", str(slug or ""))
    return f"hltv:{m.group(1)}" if m else None


def _settle_slug(nm):
    """The match key the pick log settles under (same rule as picklog.pick_row): BO3.gg's slug, else hltv-<HLTV match id>."""
    return nm.get("slug") or (f"hltv-{nm['hltv_match']}" if nm.get("hltv_match") else None)


def same_match(r, slug, st, mid=None):
    """A board row is for the graded match: its match id decides when both sides know one (2026-10-15 owner - a platform's
    listed start can differ from the graded match's by hours: Underdog listed WBT vs ENCE at 14:00, BO3.gg 12:00; a
    rematch has another id, so it never matches); otherwise the listed start within the join window.
    2026-10-18 audit: one match can carry two slugs - the HLTV fallback's "hltv-2399657" until BO3.gg lists it, then BO3.gg's
    "gamerlegion-vs-ex-rustec-16-10-2026" (GamerLegion vs ex-RUSTEC, Oct 16: lines graded on each side of the switch were
    different matches here, so a card missed its board row's same-match stake). Two different slugs are the same match only
    when both resolve to the SAME canonical HLTV match id (the fallback slug names it; a board row carries matchid's id;
    mid = the card's) - never by names or a time window."""
    if slug and r.get("match_slug"):
        if r["match_slug"] == slug:
            return True
        a, b = _slug_mid(slug) or mid, _slug_mid(r["match_slug"]) or r.get("match_id")
        return bool(a and b and str(a).startswith("hltv:") and a == b)
    rs = comparison._ts(r.get("start"))
    return bool(st and rs and abs((rs - st).total_seconds()) <= comparison.JOIN_START_MIN * 60)


TEAM_FRESH_H = 0.5        # a team page that shows a bench (status 2) or < 5 active players is re-read at most every 30 min


def team_page_suspect(td):
    """A cached BO3.gg team page that lists a benched (status 2) player or fewer than 5 active players: the lineup may
    have changed since the page's 12-h cache copy."""
    ps = [x for x in (td or {}).get("players") or [] if not x.get("is_coach")]
    return any(x.get("status") == 2 for x in ps) or sum(1 for x in ps if x.get("status") != 2) < 5


def team_fresh(b, slug, td):
    """The team page re-read with a 30-min freshness limit (the data client's team_fresh). The fresh page replaces the
    cached copy, so the next board regrade's roster check reads it too. A failed read keeps the page already read and is
    never cached (transient rule)."""
    try:
        got = b.team_fresh(slug, TEAM_FRESH_H)
        return got if isinstance(got, dict) and got.get("players") is not None else td
    except Exception:
        return td


def match_compare(team_slug, opp_slug, team, opponent, start, scope="12", book="underdog", match_slug=None):
    """Match player projection comparison (2026-10-09): every player of both teams in this match - OUR projection for
    kills and headshots, the graded Underdog line for the same match and maps when one exists (side, chance, grade,
    stake, freshness, data status), otherwise the projection alone and 'no available line' (no pick invented).
    Team totals only when the whole roster has a projection; never any probability arithmetic across players."""
    from datetime import datetime as _dt
    import perf_live
    st = comparison._ts(start)
    # one platform's graded lines (2026-10-10: PrizePicks like Underdog); the table shows each player's STANDARD line -
    # PrizePicks goblin / demon markets stay on the board, never mixed into this table. A promo line is a standard Over /
    # Under line graded as standard (2026-10-13 audit: it was left out here and re-added from the feed as 'grading...')
    rows = [r for r in letter_containment.cs2_rows(board_payload(book)["rows"], beside=_beside)          # lc-1: held letters read Lean, 0U
            if (r.get("line_type") or r.get("odds_type") or "standard") in ("standard", "promo")]
    same = [r for r in rows if (r.get("scope") or "12") == scope and same_match(r, match_slug, st)
            and ({comparison._team_same(r.get("team_name") or r.get("team"), team), comparison._team_same(r.get("team_name") or r.get("team"), opponent)} & {True})]
    # the platform's own listed start(s) of this match (from its graded rows): feed lines carry no match id
    starts = [x for x in {st, *(comparison._ts(r.get("start")) for r in same)} if x]
    b = CS2Data()
    benched = {}                                    # team -> benched nicks (lower): never in a lineup or a team total
    try:
        rosters = {}
        for slug, name in ((team_slug, team), (opp_slug, opponent)):
            try:
                td = b.team(slug) if slug else {}
                if slug and team_page_suspect(td):
                    td = team_fresh(b, slug, td)        # bench / lineup change: one short-TTL re-read (kept on failure)
                # active players only: BO3.gg status 2 = benched (not in the lineup)
                rosters[name] = [x.get("nickname") for x in (td.get("players") or [])
                                 if not x.get("is_coach") and x.get("nickname") and x.get("status") != 2]
                benched[name] = {x["nickname"].lower() for x in (td.get("players") or [])
                                 if not x.get("is_coach") and x.get("nickname") and x.get("status") == 2}
            except Exception:
                rosters[name] = []
    finally:
        b.close()
    def side_of(r):
        if comparison._team_same(r.get("team_name") or r.get("team"), team):
            return team
        return opponent
    players = {}                                    # (team, nick lower) -> entry
    for name, nicks in rosters.items():
        for n in nicks:
            players[(name, n.lower())] = {"nick": n, "team": name, "kills": None, "hs": None}
    for r in same:
        nk = (r.get("nick") or r["player"])
        # a benched player with a book line (2026-10-13 audit: he was put back into the lineup and the team total, labelled
        # 'not on roster page'): his line is shown, labelled benched, and never counted in a lineup or a total
        bn = nk.lower() in benched.get(side_of(r), ())
        e = players.setdefault((side_of(r), nk.lower()), dict({"nick": nk, "team": side_of(r), "kills": None, "hs": None},
                                                              **({"benched": True} if bn else {"not_on_roster_page": True})))
        if r.get("odds_type") == "promo" and (e.get(r["prop"]) or {}).get("line") is not None:
            continue                                # the player's standard line is the table's line; a promo line never replaces it
        e[r["prop"]] = {"proj": r.get("proj"), "line": r["line"], "side": r.get("side"), "p": r.get("p"), "grade": r.get("grade"),
                        "units": r.get("units"), "units_full": r.get("units_full"), "graded_at": r.get("graded_at"), "dstat": r.get("dstat"),
                        **({"units_model": r["units_model"]} if "units_model" in r else {}),      # ua-1
                        "source": r.get("source"), "state": r.get("state"), "ud_team": r.get("team"), "ud_opponent": r.get("opponent"),
                        "reason": r.get("reason"), "kept": bool(r.get("hltv_retry")), "retry_cause": r.get("retry_cause"),
                        "unavailable": r.get("unavailable"), "model_grade": r.get("model_grade"),   # display gd-1
                        "stake_reason": r.get("stake_reason"), "available": r.get("available"),
                        # night/consistency 2026-10-23: the row's push mass (the chance's denominator is shown the same way
                        # as on the board / card) and its identity (model version, match id, row id, cap words)
                        "model_outcomes": r.get("model_outcomes"), "graded_model": r.get("graded_model"),
                        "match_id": r.get("match_id"), "row_id": r.get("id"), "cap_n": r.get("cap_n"),
                        "cap_reason": r.get("cap_reason"), "player_id": r.get("player_id")}
    # offered but not graded yet (2026-10-11 audit: damyo's 31.5 showed 'No available line' while it was grading)
    try:                                            # the feed as already read (never a blocking first read here)
        feed = (prizepicks.board()["rows"] if book == "prizepicks" else
                underdog.board()["rows"] if (underdog._BOARD.get("at") or underdog._BOARD.get("tried")) else [])
    except Exception:
        feed = []
    for r in feed:
        if (r.get("line_type") or r.get("odds_type") or "standard") not in ("standard", "promo") or (r.get("scope") or "12") != scope:
            continue
        fs = comparison._ts(r.get("start"))
        if not (fs and any(abs((fs - x).total_seconds()) <= comparison.JOIN_START_MIN * 60 for x in starts)):
            continue
        if not ({comparison._team_same(r.get("team"), team), comparison._team_same(r.get("team"), opponent)} & {True}):
            continue
        tm_ = team if comparison._team_same(r.get("team"), team) else opponent
        e = players.get((tm_, str(r.get("player") or "").lower()))
        if e is not None and e.get(r.get("prop")) is None:
            e[r["prop"]] = {"proj": None, "line": r.get("line"), "pending": True}
    # graded on the other platform (a BO3.gg-history projection the board made): its projection, not 'no projection'
    others = {}
    try:                                            # both platforms' graded rows (this answer is shared per match for 120 s)
        both = _both_boards()
    except Exception:
        both = _BS_CACHE[1] or []
    for r in both:
        if (r.get("scope") or "12") == scope and r.get("proj") is not None and same_match(r, match_slug, st):
            others.setdefault((str(r.get("nick") or r.get("player") or "").lower(), r.get("prop")), r)
    # same day and LAN / online setting as the graded rows (2026-10-10 audit: these used today's date and no LAN /
    # online blend, so a no-line projection was not comparable with the graded ones next to it)
    import cs2_scout
    day = cs2_scout.match_day(start)
    tn = next((r.get("tonight") for r in same if r.get("tonight")), None)
    lan = None if tn is None else tn == "lan"
    for (tname, _), e in players.items():          # projections for props without a graded line
        for prop in ("kills", "hs"):
            if e[prop] is None or e[prop].get("pending"):
                pend = (e[prop] or {}).get("line") if e[prop] else None
                o = others.get((e["nick"].lower(), prop))
                if o is not None and o.get("source") and o.get("source") != "HLTV":
                    pr = {"lambda": o["proj"], "source": o["source"]}            # the board's own (BO3.gg) projection
                else:
                    try:
                        pr = perf_live.projection(e["nick"], tname, opponent if tname == team else team, lan, scope, prop, day)
                    except Exception as ex:
                        pr = {"error": "HLTV database unreachable right now" if cs2_scout._transient_hltv_error(ex) else "failed"}
                    if pr and not pr.get("error") and pr.get("player_maps") == 0:
                        pr = {"error": "no HLTV maps in the last 420 days"}       # a pro-average number is no projection
                if pr and not pr.get("error") and pr.get("lambda") is not None:
                    e[prop] = {"proj": round(pr["lambda"], 2), "line": pend, "no_line": pend is None, "pending": pend is not None,
                               "source": pr.get("source") or "HLTV", "dq": pr.get("data_quality")}
                else:
                    e[prop] = {"proj": None, "line": pend, "no_line": pend is None, "pending": pend is not None,
                               "note": "HLTV database unreachable right now" if "unreachable" in str((pr or {}).get("error"))
                               else "no HLTV history"}
    out = []
    for tname in (team, opponent):
        shown = [e for (t, _), e in players.items() if t == tname]
        ps = [e for e in shown if not e.get("benched")]      # lineups and totals: active players only
        # team totals need the 5 who actually play: Underdog's lineup when it lists exactly 5, else a roster page of
        # exactly 5; otherwise no total (a 6-man roster page would inflate it)
        lined = [e for e in ps if any((e[p] or {}).get("line") is not None for p in ("kills", "hs"))]
        five = lined if len(lined) == 5 else ps if len(ps) == 5 else None
        basis = (("PrizePicks" if book == "prizepicks" else "Underdog") + " lineup" if five is lined and len(lined) == 5
                 else "roster page" if five else None)
        covered = sum(1 for e in (five or ps) if all((e[p] or {}).get("proj") is not None for p in ("kills", "hs")))
        full = bool(five) and covered == 5
        summ = {prop: (round(sum((e[prop] or {}).get("proj") or 0 for e in five), 1) if full else None) for prop in ("kills", "hs")}
        out.append({"team": tname, "players": shown, "summary": dict(summ, complete=full, covered=covered, roster=len(ps), basis=basis,
                                                                     lineup=[e["nick"] for e in five] if five else None),
                    "exposure": team_exposure(shown)})
    return {"match": {"team": team, "opponent": opponent, "start": start, "scope": scope}, "teams": out,
            "at": _dt.now(timezone.utc).isoformat(timespec="seconds")}


def team_exposure(players):
    """Shared exposure of one team's graded lines in a match (both props, every side): only picks with a stake count -
    a 0-unit Lean is not exposure (2026-10-11: 'same player both props' listed Leans). Leans are counted apart."""
    picks, leans, both = [], 0, []
    for e in players:
        staked = {}
        for prop in ("kills", "hs"):
            c = e.get(prop) or {}
            if c.get("line") is None or not c.get("side"):
                continue
            if units_all.staked(c):             # ua-1: the model's stake (a floor stake is no exposure pick)
                picks.append(c)
                staked[prop] = "Over" if c["side"] == "More" else "Under"
            else:
                leans += 1
        if len(staked) == 2:
            both.append({"nick": e.get("nick"), "kills": staked["kills"], "hs": staked["hs"]})
    over = sum(1 for c in picks if c["side"] == "More")
    return {"picks": len(picks), "over": over, "under": len(picks) - over,
            "units": round(sum(units_all.model_units(c) or 0 for c in picks), 2), "leans": leans, "both_props": both}


def _card_match_id(res):
    """The canonical match id of a card's graded match (the same lookup as a board row's), or None (identity only)."""
    pb, nm = res.get("player_block") or {}, res.get("next_match") or {}
    if _slug_mid(nm.get("slug")):
        return _slug_mid(nm.get("slug"))
    return _row_match_id({"team_name": pb.get("playing_for") or pb.get("current_team"), "opp_name": nm.get("opponent"),
                          "start": nm.get("start"), "bo": nm.get("bo"), "event": nm.get("event")})


def card_identity(res, v, prop=None, scope=None, line=None, book=None):
    """The card verdict with the identity a board row carries (night/consistency 2026-10-23: the card sent no model version
    or match id, so a card could not be shown to be the same grade as its board row / slip leg): graded_model = the
    version that made THIS grade (a live card: the running model; an outage card keeps the board row's own); match_id =
    the board row's own id when a board lists exactly this offer (same platform, player, stat, maps, line and match -
    same_match), else the canonical id of the graded match (a platform's listed start can be hours from BO3.gg's, and a
    match with no HLTV id hashes its start, so the card's own lookup could name another id than the row's). A new dict;
    identity only, never a grade input. No network: the board snapshot is the 5 s single-flight copy."""
    if not isinstance(v, dict):
        return v
    out = dict(v)
    if not out.get("kept_from_board"):
        out["graded_model"] = picklog.MODEL_VERSION if out.get("side") else None
    mid, hit = None, None
    try:
        mid = _card_match_id(res)
    except Exception:
        pass
    try:
        if prop and line is not None:
            nick = (((res.get("player_block") or {}).get("player") or {}).get("nick") or "").lower()
            nm = res.get("next_match") or {}
            st, slug = comparison._ts(nm.get("start")), nm.get("slug")
            books = (book,) if isinstance(book, str) else tuple(book or ("underdog", "prizepicks"))
            rows = _bs_rows() if nick and (st or slug) else []
            for bk in books:
                hit = next((r for r in rows if (r.get("book") or "underdog") == bk and r.get("match_id")
                            and str(r.get("nick") or r.get("player") or "").lower() == nick and r.get("prop") == prop
                            and (r.get("scope") or "12") == (scope or "12") and float(r.get("line") or -1) == float(line)
                            and same_match(r, slug, st, mid)), None)
                if hit:
                    mid = hit["match_id"]
                    break
    except Exception:
        hit = None
    out["match_id"] = mid
    try:                                    # the slip lock rule (slip_builder.lock_time): the earlier of the exact board
        from slip_builder import lock_iso  # row's platform start (when a board lists this offer) and the graded match's
        out["lock_at"] = lock_iso({"start": (hit or {}).get("start"), "match_start": (res.get("next_match") or {}).get("start")})
    except Exception:
        out["lock_at"] = None
    return out


def card_veto(res):
    """The card's map-veto panel (veto_serve: veto-1, display only - never a grade input): the answer the background thread
    stored for this match, or None (the match is then queued for the background; nothing is computed here)."""
    try:
        import veto_serve
        return veto_serve.for_card(res)
    except Exception:
        return None


def card_map_chances(res):
    """The card's "HLTV map chances" block (mapchances: display only, weight 0 - never a grade input): hltv_mapchances'
    cached answer for the match (one query per match per 3 minutes, single flight, shared by every member; the card waits at most
    0.5 s for a refresh). None = no block. grade_use (map_weighted): "HLTV map chances used" + capture time when the flag is on
    and they fed this grade, otherwise "Shadow only - not in this grade" with vm-2's projection beside the live one."""
    try:
        import mapchances
        block = mapchances.for_card(res)
    except Exception:
        return None
    try:
        use = map_weighted.card_status(res)
        if use and use.get("used") and block is None:
            block = map_weighted.block_from_record((res.get("grader_inputs") or {}).get("map_weighted"))
        if block is not None and use:
            block = dict(block, grade_use=use)
            if use.get("used"):
                block.update(weight=1, note=None)
    except Exception:
        pass
    return block


def veto_body(match_id):
    """/api/veto: the stored panel of one canonical match id (memory only), shared by every member for VETO_TTL s."""
    try:
        import veto_serve
        return json.dumps({"match_id": match_id, "veto": veto_serve.for_match(match_id)}, default=str).encode()
    except Exception:
        return json.dumps({"match_id": match_id, "veto": None}).encode()


VETO_TTL = 30
_RQ = {"t": 0.0, "n": 0, "busy": False}
BUSY_RPS = 20              # more requests a second than this = members are being served: background veto work waits


def members_busy():
    """True while the server answers more than BUSY_RPS requests a second (sampled once a second; no lock, no I/O): the
    veto background (veto_serve.BUSY) steps aside so a member crowd never queues behind its CPU work."""
    now = time.time()
    if now - _RQ["t"] >= 1.0:
        n = STATS["requests"]
        _RQ["busy"] = _RQ["t"] > 0 and (n - _RQ["n"]) / (now - _RQ["t"]) > BUSY_RPS
        _RQ.update(t=now, n=n)
    return _RQ["busy"]


def _row_match_id(row):
    """matchid.match_id_for_row, or None while matchid's tables are still loading (a member request never waits for the
    first HLTV read - the boot thread does it) or if linking fails. Identity only: no grade reads it."""
    try:
        import matchid
        return matchid.match_id_for_row(row) if matchid.ready() else None
    except Exception:
        return None


def _iso_any(t):
    if t in (None, "", 0):
        return None
    if isinstance(t, (int, float)):
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")
    return str(t)


def feed_meta(book, b=None):
    """When OUR server read the platform's feed into its cache (observed_at) - distinct from the provider's own times -
    and the feed's state. b: a board() answer already in hand (the board pass's own snapshot)."""
    try:
        b = b if b is not None else (prizepicks.board() if book == "prizepicks" else underdog.board())
    except Exception:
        return None
    if book == "prizepicks":
        return {"book": book, "observed_at": _iso_any(b.get("ingested_at")), "provider_read_at": _iso_any(b.get("at")),
                "feed_state": b.get("state")}
    return {"book": book, "observed_at": _iso_any(b.get("at")), "provider_read_at": None,
            "feed_state": "failed" if b.get("error") else ("ok" if b.get("at") else "loading")}


def quote_record(book, r, meta):
    """One platform's offer exactly as read: ids, line, market type, the sides offered, prices / payouts, the provider's
    timestamps and when our cache read it (pl-2 anchor inputs, 2026-10-15)."""
    if book == "prizepicks":
        mt = r.get("odds_type") or "standard"
        over, under = r.get("over_available"), r.get("under_available")
    else:
        mt = "alt" if r.get("alt") else "standard"
        # An explicit pause is distinct from a feed that did not report a
        # side. Old rows without availability still use the original terms.
        over = False if r.get("over_available") is False else (True if r.get("higher") is not None else None)
        under = False if r.get("under_available") is False else (True if r.get("lower") is not None else None)
        if over is False or under is False:
            r = dict(r)
            if over is False:
                r.update(higher=None, price_higher=None)
            if under is False:
                r.update(lower=None, price_lower=None)
    return {"book": book, "source_id": r.get("id"), "market_id": r.get("market_id"), "line": r.get("line"), "market_type": mt,
            "over_offered": over, "under_offered": under, "price_over": r.get("price_higher"), "price_under": r.get("price_lower"),
            "payout_over": r.get("higher"), "payout_under": r.get("lower"), "source_updated_at": r.get("updated_at"),
            "source_seen_at": r.get("seen_at"), **{k: (meta or {}).get(k) for k in ("observed_at", "provider_read_at", "feed_state")}}


def other_anchor(book, player_id, slug, st, prop, scope):
    """The OTHER platform's offer for exactly this player (BO3.gg id from its own board grade) x canonical match x stat x
    maps, from its feed cache at this moment. -> (quote record | None, reason | None). Unknown identity = no anchor."""
    ob = "underdog" if book == "prizepicks" else "prizepicks"
    try:
        b = prizepicks.board() if ob == "prizepicks" else underdog.board()
    except Exception:
        return None, "other platform feed unreadable"
    meta = feed_meta(ob, b)
    if not player_id:
        return None, "player id unknown"
    cand = []
    for x in b.get("rows") or []:
        if x.get("prop") != prop or (x.get("scope") or "12") != scope:
            continue
        gb = BOARD.get(x.get("id")) or {}
        if gb.get("player_id") != player_id or not same_match({"match_slug": gb.get("match_slug"), "start": x.get("start")}, slug, st):
            continue
        cand.append(x)
    if not cand:
        return None, "no identified line of the other platform for this player / match / stat / maps in its current read"
    if ob == "underdog":
        std = [x for x in cand if not x.get("alt")]
    else:
        std = [x for x in cand if (x.get("odds_type") or "standard") in ("standard", "promo")]
    if not std:
        return None, "the other platform offers only adjusted / alternate lines here"
    plain = [x for x in std if (x.get("odds_type") or "standard") == "standard"]
    pick = plain if plain else std
    if len(pick) > 1:
        return None, f"ambiguous: {len(pick)} standard lines on the other platform"
    return dict(quote_record(ob, pick[0], meta), matched_on="player_id + canonical match + stat + maps"), None


def board_at_iso(book):
    """The fetch time of a platform's board as ISO UTC (None when unknown) - recorded with each board forecast's quote."""
    try:
        b = prizepicks.board() if book == "prizepicks" else underdog.board()
        at = b.get("at")
        return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds") if isinstance(at, (int, float)) and at else (at or None)
    except Exception:
        return None

_OPS = {"at": 0.0, "out": None}
OPS_TTL = 60


def _age_s(t, now):
    ts = comparison._ts(t) if not isinstance(t, (int, float)) else (datetime.fromtimestamp(t, timezone.utc) if t else None)
    return round((now - ts).total_seconds()) if ts else None


def _check(state, **kw):
    return dict(kw, state=state)


MEM_WARMUP_MIN = 20
PERF_INPUT_FAIL_H = 1.0      # a STALE N0 whose last verified evaluation is older than this fails (the monitor runs every 2-3 h)


def perf_input_check(now):
    """The CS2 performance-model input revision N0 (perf_live): warn while it is STALE (a refused or failed re-evaluation
    keeps the last verified set, newer matches out), fail once that set is PERF_INPUT_FAIL_H old. Reads the status only -
    never evaluates N0. Not loaded yet / not stale = ok (an idle evaluation is not refreshed, so its age alone means nothing)."""
    import perf_live
    st = perf_live.input_status()
    ev, stale = st.get("evaluated_at"), bool(st.get("stale"))
    age_h = round((now.timestamp() - ev) / 3600, 2) if isinstance(ev, (int, float)) and ev else None
    state = ("fail" if age_h is None or age_h >= PERF_INPUT_FAIL_H else "warn") if stale else "ok"
    ref = st.get("last_refused") or {}
    return _check(state, stale=stale, evaluated_age_h=age_h, fail_h=PERF_INPUT_FAIL_H, sha=(st.get("pinned") or "").split("sha=")[-1][:12] or None,
                  last_error=(st.get("last_error") or None) and str(st["last_error"])[:240],
                  refused_in=[x.get("matchid") for x in (ref.get("in") or [])][:5] or None, resume_switch=st.get("resume_switch"))


def _lag_attention(lag, now):
    """Count and classify one read of the same rows. Absent evidence warns and never advertises zero."""
    n = lag.get("open_after_8h")
    if os.getenv("CS2_LAG_SPLIT_1220", "1").strip() == "0":
        if n is None:
            lag.update(picklog.settlement_lag(now))
        return lag.get("open_after_8h")

    def incomplete(reason):
        lag["split_status"] = reason
        return n if n is not None else True

    try:
        from forecast_feedback import lag_summary
        sp = lag_summary.split(Path(picklog.DB), now=now, days=picklog.UNRESOLVED_AFTER_D)
    except BlockingIOError:
        return incomplete("in_progress")
    except TimeoutError:
        return incomplete("timeout")
    except Exception:
        return incomplete("unavailable")
    if sp is None:
        return incomplete("too_many_rows")
    counts = ("total", "matches", "hours", "unresolved", "unresolved_matches", "unresolved_after_days",
              "rule_pending", "needs_attention", "awaiting_source_or_identity", "unresolved_unheld", "unknown_payload",
              "attention_board", "attention_member", "overdue_held", "overdue_unheld")
    if (not isinstance(sp, dict) or any(type(sp.get(k)) is not int or sp[k] < 0 for k in counts)
            or (n is not None and sp["total"] != n)
            or sp["total"] != sp["rule_pending"] + sp["needs_attention"]
            or sp["needs_attention"] != sp["attention_member"] + sp["attention_board"]
            or sp["needs_attention"] != sp["awaiting_source_or_identity"] + sp["unresolved_unheld"] + sp["unknown_payload"]
            or sp["unresolved"] != sp["overdue_held"] + sp["overdue_unheld"]
            or sp["overdue_held"] > sp["rule_pending"] or sp["overdue_unheld"] > sp["needs_attention"]):
        return incomplete("inconsistent")
    lag.update({k: sp[k] for k in counts if k != "total"})
    if type(sp.get("held_member")) is int and 0 <= sp["held_member"] <= sp["rule_pending"]:
        lag["held_member"] = sp["held_member"]       # members' own picks among the rule holds: the watch asks whether anybody waits
    lag.update(open_after_8h=sp["total"], oldest_start=sp["oldest_start"], split_status="complete")
    return sp["needs_attention"]


def ops_checks(now=None):
    """Operational checks for /health (2026-10-18 release brief, section 5) - each reads the real input state, never a
    provider request: platform feed ages and failures, odds sources' upstream ages (a cache read never counts as a new
    quote), the HLTV database, the grading backlog, container memory and its growth, and settlement lag. Cached OPS_TTL s.
    state: ok / warn / fail (the thresholds are listed with each value)."""
    t = time.time()
    if now is None and _OPS["out"] is not None and t - _OPS["at"] < OPS_TTL:
        return _OPS["out"]
    now = now or datetime.now(timezone.utc)
    out = {}
    try:
        ub = underdog._BOARD
        a = _age_s(ub.get("at"), now) if ub.get("at") else None
        out["feed_underdog"] = _check("fail" if a is None or a > 1800 else "warn" if a > 600 or ub.get("error") else "ok",
                                      age_s=a, warn_s=600, fail_s=1800, error=member_source_note(ub.get("error")), lines=len(ub.get("rows") or []),
                                      consecutive_failures=ub.get("fails", 0), next_read_wait_s=underdog.next_wait())   # esgaps-1211 backoff
    except Exception as e:
        out["feed_underdog"] = _check("fail", error=type(e).__name__)
    try:
        pb = prizepicks.board()
        a = _age_s(pb.get("at"), now) if pb.get("at") else None
        out["feed_prizepicks"] = _check("fail" if a is None or a > 1800 else "warn" if a > 600 or pb.get("state") not in ("ok", "empty") else "ok",
                                        age_s=a, warn_s=600, fail_s=1800, feed_state=pb.get("state"), lines=len(pb.get("rows") or []))
    except Exception as e:
        out["feed_prizepicks"] = _check("fail", error=type(e).__name__)
    try:                                   # upstream retrieval time of the quotes being served (not our cache read time)
        import thunderpick
        ps = thunderpick.public_state() or {}
        a = _age_s(ps.get("retrieved_at"), now)
        out["odds_thunderpick"] = _check("warn" if a is None or a > 3600 else "ok", upstream_age_s=a, warn_s=3600,
                                         policy_limit_s=4500, state_label=ps.get("label"), last_success_at=ps.get("last_success_at"))
    except Exception as e:
        out["odds_thunderpick"] = _check("warn", error=type(e).__name__)
    try:
        import moneyline
        for name, st in moneyline.status().items():
            out[f"odds_{name}"] = _check("ok" if st.get("ok") else "warn" if (st.get("consecutive_failures") or 0) < 5 else "fail",
                                         age_s=st.get("age_s"), consecutive_failures=st.get("consecutive_failures"))
    except Exception as e:
        out["odds_exchanges"] = _check("warn", error=type(e).__name__)
    try:                                   # moneyline quote store (ml_store alerts: memory only, thresholds listed)
        import ml_store
        a = ml_store.alerts(now_ts=now.timestamp())
        out["ml_store"] = _check("warn" if a["state"] == "alert" else "ok", alert_state=a["state"], on=a["on"],
                                 thresholds=a["thresholds"])
    except Exception as e:
        out["ml_store"] = _check("warn", error=type(e).__name__)
    try:
        hs = hltv.public_status()
        rev = picklog.data_revision() or ""
        md = re.search(r"max_date=(\d{4}-\d{2}-\d{2})", rev)
        days = (now.date() - datetime.strptime(md.group(1), "%Y-%m-%d").date()).days if md else None
        out["hltv_db"] = _check("fail" if hs.get("breaker_on") or not hs.get("configured") else "warn" if days is None or days > 2 else "ok",
                                breaker_on=hs.get("breaker_on"), latest_match_day_age_d=days, warn_d=2)
    except Exception as e:
        out["hltv_db"] = _check("warn", error=type(e).__name__)
    try:                                   # listed, not-started lines without a current grade, and the oldest grade shown
        rows = [r for bk in ("underdog", "prizepicks") for r in ((prizepicks.board() if bk == "prizepicks" else underdog.board()).get("rows") or [])
                if not _started(r.get("start"), now)]
        graded = [BOARD.get(r["id"]) for r in rows if (BOARD.get(r["id"]) or {}).get("side")]
        ages = [_age_s(g.get("graded_at"), now) for g in graded if g.get("graded_at")]
        share = round(1 - len(graded) / len(rows), 3) if rows else 0.0
        oldest = max([a for a in ages if a is not None], default=None)
        out["grading_backlog"] = _check("warn" if share > 0.3 or (oldest or 0) > 2700 else "ok", listed=len(rows), graded=len(graded),
                                        ungraded_share=share, warn_share=0.3, oldest_grade_age_s=oldest, warn_age_s=2700)
    except Exception as e:
        out["grading_backlog"] = _check("warn", error=type(e).__name__)
    try:
        import membudget
        m = membudget.process_memory()
        lim = m.get("container_limit_mb") or 0
        # growth over the last hour of one-minute samples, leaving out the first MEM_WARMUP_MIN after the process started:
        # that is the caches filling to their budgets (2026-10-18 soak: ~600 MB in the first minutes after every deploy read
        # as 943 MB/h "growth"); real growth after it still warns
        allh = [h for h in list(membudget.HISTORY) if h.get("anon") is not None]
        hist = allh[MEM_WARMUP_MIN:][-60:]
        # audit-1215 #32: median of the first 5 vs the last 5 samples (one spike or trim at either end is not "growth")
        med5 = lambda xs: sorted(h["anon"] for h in xs)[2]
        growth = round((med5(hist[-5:]) - med5(hist[:5])) * 60 / (len(hist) - 5), 1) if len(hist) >= 10 else None
        anon_share = round(m["container_anon_mb"] / lim, 3) if lim and m.get("container_anon_mb") else None
        kills = (m.get("container_events") or {}).get("oom_kill")
        out["memory"] = _check("fail" if kills else "warn" if (anon_share or 0) > 0.8 or (growth or 0) > 150 else "ok",
                               total_mb=m.get("container_mb"), anon_mb=m.get("container_anon_mb"), limit_mb=lim or None,
                               anon_share=anon_share, warn_share=0.8, anon_growth_mb_per_h=growth, warn_growth=150,
                               growth_window_min=len(hist), warming_up=len(allh) < MEM_WARMUP_MIN + 10,
                               limit_hits=(m.get("container_events") or {}).get("max"), oom_kills=kills)
    except Exception as e:
        out["memory"] = _check("warn", error=type(e).__name__)
    try:                                   # picks still open 8 h after their listed start (a BO3 is over well before)
        out["settlement_lag"] = _check("ok")
        out["settlement_lag"]["state"] = "warn" if _lag_attention(out["settlement_lag"], now) else "ok"
    except Exception as e:
        out["settlement_lag"] = _check("warn", error=type(e).__name__)
    try:                                   # audit 2026-11-28: age of the live cm-2 tables (Maps 1-2 kills / HS projections)
        import cs2_holds
        fr = cs2_holds.freshness(now)
        if fr["age_h"] is None:
            st_ = "warn" if hltv_required() else "ok"         # no tables where the HLTV database is required
        else:
            st_ = "warn" if fr["age_h"] > fr["warn_h"] or (fr["max_age_h"] and fr["age_h"] > fr["max_age_h"]) else "ok"
        out["cm2_tables"] = _check(st_, **fr)
    except Exception as e:
        out["cm2_tables"] = _check("warn", error=type(e).__name__)
    try:                                   # 2026-12-10: N0 sat STALE for 6 days (shrink guard refusing) and nothing alerted
        out["perf_input"] = perf_input_check(now)
    except Exception as e:
        out["perf_input"] = _check("warn", error=type(e).__name__)
    try:                                   # esm-1211: success age of every periodic CS2 / LoL / Dota stage (ops_freshness.py)
        import ops_freshness
        out.update(ops_freshness.collect(sys.modules[__name__], now))
    except Exception as e:
        out["freshness"] = _check("warn", error=type(e).__name__)
    try:                                   # speed-storage-1217: days until /data or a capped store stops recording
        import storage_runway
        if storage_runway.on() and os.environ.get("CS2_DATA_DIR"):      # the deployed volume only: a dev checkout is not sampled
            import dota_capture
            rows, sizes = storage_runway.cached(DATA_DIR, LOL_CENTER, dota_capture.journal_dir())
            out["storage_runway"] = _check({"page": "fail"}.get(storage_runway.worst(rows), storage_runway.worst(rows)),
                                           stores=rows, sizes=sizes, warn_days=storage_runway.WARN_DAYS, fail_days=storage_runway.PAGE_DAYS)
    except Exception as e:
        out["storage_runway"] = _check("warn", error=type(e).__name__)
    rank = {"ok": 0, "warn": 1, "fail": 2}
    res = {"state": max((c.get("state", "warn") for c in out.values()), key=lambda x: rank.get(x, 1)), "at": now.isoformat(timespec="seconds"),
           "checks": out}
    _OPS.update(at=t, out=res)
    return res


STUDIO_MOVE_LOOKUPS = 300      # different closing rows looked up by ident per request (every copy of a leg shares its lookup)
STUDIO_MOVE_FALLBACKS = 100    # different legs looked up by exact slug when their ident has no closing row (cache misses only)


def _studio_moves(batches, picks, res, now=None):
    """SCOUT_LINE_MOVE_NOTES (wording only): {(id(slip), leg index): closing_lines.move_note} for the settled studio legs whose
    line was bumped between opening and close, the leg's own line sitting between the two. Each leg's result (res) and every
    slip outcome stay as they are. Closing rows: the leg's ident (canonical match id, platform, line type) in one chunked,
    indexed read; a leg without one by its EXACT match slug (closing_lines.find_for_leg). Both behind the bounded lookup cache,
    on one read-only connection per request. The caps count DIFFERENT lookups, so a leg repeated across many slips gets its
    note on every one of them. None with the flag off; {} when anything fails (the history still shows)."""
    try:
        import closing_lines as cl
        if not cl.move_notes_on():
            return None
        now_ts = time.time() if now is None else now.timestamp()
        actual = slip_batches.leg_actual_from_picks(picks)
        items = []
        for b in batches:
            for ss in (b.get("slips") or {}).values():
                for s_ in ss:
                    for i, l in enumerate(s_.get("legs") or []):
                        if l.get("prop") == "moneyline" or res(l) not in ("hit", "miss", "push"):
                            continue
                        a = actual(l)
                        if not isinstance(a, (int, float)):
                            continue
                        book = l.get("book") or s_.get("book") or "underdog"
                        et = s_.get("entry_type")
                        x = {"book": book, "odds_type": et if book == "prizepicks" and et in ("goblin", "demon") else "standard",
                             "match_id": l.get("match_id"), "match_slug": l.get("match_slug"), "nick": l.get("nick") or l.get("player"),
                             "prop": l.get("prop"), "scope": l.get("scope") or "12"}
                        items.append(((id(s_), i), l, x, cl.ident(x), a))
        idents = list(dict.fromkeys(k for _, _, _, k, _ in items if k))[:STUDIO_MOVE_LOOKUPS]
        starts = {}
        for _, l, _, k, _ in items:
            if k and k not in starts:
                starts[k] = l.get("start") or l.get("match_start")
        reader = cl.Reader()
        try:
            rows = cl.lookup_idents(idents, now=now_ts, starts=starts, reader=reader)
            asked, out, fallbacks, by_leg = set(idents), {}, 0, {}
            for key, l, x, k, a in items:
                if k and k not in asked:
                    continue                   # past the cap of different lookups: no note rather than a guessed one
                row = rows.get(k) if k else None
                if row is None:
                    args = (cl.norm(x["nick"]), x["prop"], x["scope"], x["book"], x["odds_type"], l.get("match_slug"),
                            l.get("start") or l.get("match_start"))
                    lk = cl.leg_key(*args)
                    if lk in by_leg:
                        row = by_leg[lk]
                    else:
                        hit, row = cl.leg_cached(lk, now_ts)
                        if not hit:
                            if fallbacks >= STUDIO_MOVE_FALLBACKS:
                                continue
                            fallbacks += 1     # only a read counts: a cached answer is free
                            row = cl.find_for_leg(*args, now=now_ts, reader=reader)
                        by_leg[lk] = row
                mv = cl.row_note(row, l.get("line"), a, x["book"])
                if mv:
                    out[key] = mv
            return out
        finally:
            reader.close()
    except Exception:
        return {}


def studio_history_payload(batches, now=None):
    """Leg results and slip outcomes for member_batches() (pure apart from the pick-log read)."""
    import slip_builder
    now = now or datetime.now(timezone.utc)
    legs = [l for b in batches for ss in (b.get("slips") or {}).values() for s_ in ss for l in s_.get("legs") or []]
    picks = picklog.rows_for_matches({l.get("match_slug") for l in legs})
    res = slip_batches.leg_result_from_picks(picks)
    moves = _studio_moves(batches, picks, res, now)
    out = []
    for b in batches:
        slips = []
        for ss in (b.get("slips") or {}).values():
            for s_ in ss:
                rs = [res(l) if l.get("prop") != "moneyline" else None for l in s_.get("legs") or []]
                if moves is not None:          # SCOUT_LINE_MOVE_NOTES: parallel to leg_results, wording only
                    s_ = dict(s_, leg_moves=[moves.get((id(s_), i)) for i in range(len(s_.get("legs") or []))])
                # the ONE lock rule (slip_builder.lock_time: listed start, graded match start, saved lock - 2026-10-26
                # audit: only the listed start counted, so a slip locked at the graded start read 'not started')
                started = any((lt_ := slip_builder.lock_time(l)) is not None and lt_ <= now for l in s_.get("legs") or [])
                outcome = ("lost" if "miss" in rs else "won" if rs and all(r == "hit" for r in rs)
                           else "reduced" if rs and all(r in ("hit", "push", "void") for r in rs) else "in play" if started else "not started")
                slips.append(dict(s_, leg_results=rs, started=started, outcome=outcome))
        out.append({"batch_id": b["batch_id"], "created_at": b.get("created_at"), "closed_at": b.get("closed_at"),
                    "builder_version": b.get("builder_version"), "slips": slips})
    return {"at": now.isoformat(timespec="seconds"), "batches": out}


def content_book_page():
    """The live content book: today's verified drafts on both platforms (posts.drafts - saved forecast + line offered now),
    the board's own facts (other platform's line, opening line) and the Results tab's current figures."""
    import content_book
    import posts
    drafts, rows, skipped = [], [], 0
    for bk in ("prizepicks", "underdog"):
        try:
            b = board_payload(bk)["rows"]
            rows += b
            d = posts.drafts(b, bk, picklog.DB, min_grade="B-", lines=_beside)
            drafts += d["drafts"]
            skipped += len(d["skipped"])
        except Exception:
            traceback.print_exc()
    drafts.sort(key=lambda d: (posts.LETTERS.index(d["grade"]), -(d["chance"] or 0)))
    res = None
    try:
        r = results_payload() or {}
        pk = r.get("picks") or {}
        if pk.get("picks"):
            res = (f"{pk['picks']} picks in {pk.get('matches')} matches: printed {pk['printed'] * 100:.1f}% average chance, "
                   f"won {pk['observed'] * 100:.1f}% (pushes counted separately, not in the rate), as of {r.get('as_of')}")
    except Exception:
        res = None
    return content_book.page(content_book.live_scripts(drafts, rows), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                             skipped, res)


_MAP1_STATUS = [0.0, None]                            # (time, results_view.map1_status) - admin diagnostics, 5 min


def _p1_export():
    # Member reads must not run learning.connect(): it initializes/migrates the
    # schema and can wait on the learning worker's write transaction.
    import sqlite3
    import learning
    path = Path(learning.DB_PATH)
    if not path.exists():
        return {}
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    con.row_factory = sqlite3.Row
    try:
        # A first learning run may not have committed its schema/export yet.
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return {}
        return learning._meta(con, "p1_units") or {}
    finally:
        con.close()


def _p1_export_printed():
    """The P1 export at the chance members were shown: rows logged after ec-1 went live at their calibrated chance
    (esports_cal.forward_export), earlier rows as logged. The record, its letters and the EV gate read this; the slip
    ranking table (fitted on the model's own chance) reads _p1_export()."""
    return esports_cal.forward_export(_p1_export())


def results_payload():
    """Member Results (results_view.member_results) from the learning cycle's stored P1 export. Map 1 stays off it until
    Map 1 has results_view.MAP1_RESULTS_MIN_STAKED settled staked units (owner 2026-10-25); the count is cached here too."""
    import results_view
    ex = _p1_export()
    _MAP1_STATUS[:] = [time.time(), results_view.map1_status(ex)]
    return results_view.member_results(esports_cal.forward_export(ex))


def map_chance_check_status():
    """Admin diagnostics: HLTV's last pre-start map chances vs the maps played, hit rate per match (mapchances, cached
    5 minutes; never a grade input)."""
    try:
        import mapchances
        return mapchances.report_cached()
    except Exception:
        return None


def closing_lines_status():
    """Admin diagnostics (SCOUT_CLOSING_LINES): pick-log lines vs the closing lines saved at lock, CLV in line points by group
    and platform (closing_lines.clv_report, cached 5 minutes, bounded reads; never a grade input)."""
    try:
        import closing_lines
        return closing_lines.report_cached(picklog._read_db)
    except Exception:
        return None


START_GAP_MIN_H = 1.0


def cs2_start_gaps(min_h=START_GAP_MIN_H, limit=50):
    """fix-cs2-1220 DEF-3 (admin diagnostics only, never on a member page): CS2 board lines whose platform's own listed start
    differs from the graded match's start (HLTV next_match) by more than min_h hours - e.g. one platform listing a match 3 h
    before HLTV and the other platform. Nothing here changes a lock, a grade or a display: each line still locks at the
    EARLIER of the two (slip_builder.lock_time). Reads only the feeds' in-memory rows (never starts a feed read)."""
    from slip_builder import _ts as _sb_ts               # aware UTC (a start without an offset = UTC), None when unreadable
    groups = {}
    feeds = (("underdog", lambda: underdog._BOARD.get("rows")), ("prizepicks", lambda: prizepicks._S.get("rows")))
    for book, rows_of in feeds:
        try:
            rows = list(rows_of() or [])
        except Exception:
            continue
        for r in rows:
            try:
                g = BOARD.get(r.get("id")) or {}
                a, b = _sb_ts(r.get("start")), _sb_ts(g.get("match_start"))
                if a is None or b is None or abs((a - b).total_seconds()) <= min_h * 3600:
                    continue
                match = g.get("settle_slug") or g.get("match_slug") or r.get("match_id")
                k = (str(match), book, a.isoformat(timespec="minutes"), b.isoformat(timespec="minutes"))
                if k not in groups:
                    groups[k] = {"match": k[0], "book": book, "book_start": k[2], "graded_match_start": k[3],
                                 "gap_h": round((a - b).total_seconds() / 3600, 2), "rows": 0}
                groups[k]["rows"] += 1
            except Exception:
                continue
    events = sorted(groups.values(), key=lambda e: (-abs(e["gap_h"]), e["match"], e["book"]))
    return {"min_gap_h": min_h, "groups": len(events), "events": events[:limit],
            "rule": "display / lock unchanged: each line locks at the earlier of its platform's start and the graded match's start"}


def map1_results_status():
    """Admin diagnostics: Map 1's settled staked P1 units vs MAP1_RESULTS_MIN_STAKED (cached 5 minutes)."""
    import results_view
    if _MAP1_STATUS[1] is None or time.time() - _MAP1_STATUS[0] > 300:
        try:
            _MAP1_STATUS[:] = [time.time(), results_view.map1_status(_p1_export())]
        except Exception as e:
            return {"staked_settled": None, "threshold": results_view.MAP1_RESULTS_MIN_STAKED, "error": str(e)[:200]}
    return dict(_MAP1_STATUS[1])


def board_payload(book="underdog"):
    """The graded board for one platform. book="prizepicks": PrizePicks' lines (prizepicks.py), each graded at its own
    line and market type; its feed state (ok / stale / failed / empty) travels with it. Default Underdog, unchanged."""
    b = prizepicks.board() if book == "prizepicks" else underdog.board()
    now = datetime.now(timezone.utc)
    rows = []
    moved = [] if os.environ.get("SCOUT_CLOSING_LINES") == "1" else None
    from slip_builder import lock_time, lock_iso
    skip_alt = book == "underdog" and underdog.balanced_on()
    for r in b["rows"]:
        if skip_alt and r.get("alt"):
            continue                                  # an ID can keep its line but lose its balanced terms
        if _started(r.get("start"), now):
            continue                                  # started on its own platform's listed start (compared as times)
        g = BOARD.get(r["id"]) or {}
        lk = lock_time({"start": r.get("start"), "match_start": g.get("match_start")})
        if lk is not None and lk <= now:
            continue                                  # the slip lock rule: the earlier of that start and the graded match's
        if not g.get("side"):
            continue                                  # not graded yet: never shown
        if g.get("graded_line") is not None and (r.get("line") is None or float(g["graded_line"]) != float(r["line"])):
            _closing_moved(moved, r, g, book)
            continue                                  # the line moved: graded afresh within seconds, never shown with the old grade
        if side_opened(g, r):
            _closing_moved(moved, r, g, book)
            continue                                  # graded before the Under was offered: regraded first, never shown meanwhile
        rows.append(dict(r, **{k: g.get(k) for k in ("grade", "side", "p", "units", "proj", "reason", "graded_at", "model_outcomes",
                                                     "nick", "state", "edge", "l10_over", "l10_n", "l10_push", "l10_avg",
                                                     "hs_pct", "p_win", "market", "team_name", "opp_name", "match_slug", "settle_slug",
                                                     "graded_line", "graded_model", "player_id", "event", "bo", "maps_known",
                                                     "dstat", "source", "support", "concern", "tonight", "hltv_retry",
                                                     "retry_cause", "cap_grade", "warn", "graded_sides",
                                                     "model_grade", "stake_reason", "available", "display_version",
                                                     "match_start")}))
        rows[-1]["scope"] = r.get("scope") or "12"
        if units_all.enabled():
            # ua-1 (popped by units_all.cs2_rows below); a row saved before ua-1 has no ua_cap yet: the floor until its regrade
            rows[-1]["_ua_cap"] = g["ua_cap"] if "ua_cap" in g else units_all.CAP_UNKNOWN
        rows[-1]["lock_at"] = lock_iso(rows[-1])      # one lock time for board, card, slip, Studio and the server recheck
        x = rows[-1]
        if x.get("model_grade") is None and x.get("side"):     # a row graded before display gd-1 (until its next regrade)
            x.update(grade_display.annotate_saved(x))
        nick = x.get("nick") or x.get("player") or ""
        # roles (slip builder + display only; True / False / None = unknown, with the source)
        x["awp"], x["awp_src"] = awp_role(nick, g, x.get("hs_pct"), x.get("team_name") or x.get("team"))
        # confirmed = explicit role data (HLTV weapon stats, Liquipedia, a confirmed role change rf-1205); measured = BO3.gg body-shot rate;
        # inferred = known list / HS% - an inferred role is never treated as confirmed (slips)
        src = (x["awp_src"] or "").lower()
        x["awp_conf"] = (None if x["awp"] is None else "confirmed" if src.startswith(("hltv", "liquipedia", "role change"))
                         else "measured" if src.startswith("bo3") else "inferred")
        x["igl"], x["igl_src"] = roles.igl_role(nick, x.get("team_name") or x.get("team"))
        # role tag (display only, role_display.py): the Liquipedia listing first, cs2_roles' stat role where none (one text on
        # the board row, card, matchroom desk and hub card); None = no role. team_name only (no feed-team fallback): the card
        # (card_role_label) has no feed team, so both read the same inputs. Benched (BO3.gg status 2) = none.
        tn, bn = x.get("team_name"), bool(g.get("role_benched"))
        x["role_label"] = role_display.cs2_label(nick, tn, g.get("own_teams") or (), bn, cs2_roles.card_role(nick, tn, benched=bn, facts=True))
    for x in rows:
        x["book"] = x.get("book") or "underdog"
        x["match_id"] = _row_match_id(x)         # canonical match id (matchid.py): the same on every platform; None = unlinked
        x["unavailable"] = side_unavailable(x)   # the feed no longer offers this side: shown as such, never actionable
    # ec-1 (gradecore/chance_cal.py): the printed chance, letter and stake from the calibrated chance - display only, after the
    # pick log; BOARD and every logged forecast keep the model's own (p_raw / grade_raw / units_raw ride along)
    rows = esports_cal.cs2_rows(rows)
    _cap_same_result(rows)                    # within this platform: a slip is one platform's entry
    for x in rows:                            # why a stake is capped + warning marker (display only, sorting clean picks first)
        cg = x.pop("cap_grade", None)
        cg = _legacy_cap_words(x.get("reason")) if cg is None else cg
        cut = x.get("cap_n") if (x.get("units_full") or 0) > (x.get("units") or 0) else None   # the cap cut THIS row (0.5U floor)
        x["cap_reason"] = cap_reason_text(cg if (x.get("units") or 0) > 0 else [], cut)
        x["flagged"] = bool((x.get("dstat") or ["ok"])[0] in ("verify", "limited") or x.pop("warn", False))
    # ua-1 (owner 2026-11-30, every prop with a Grader side carries a stake): LAST, after the same-match cap and its cap_reason,
    # so the cap and its words work on the model's stake; units_model keeps that stake for every selection path
    units_all.cs2_rows(rows)
    for x in rows:                            # nw-1220: frozen model files' reason phrases in neutral words (text only)
        for k in ("reason", "stake_reason", "source"):
            if isinstance(x.get(k), str):
                x[k] = grade_display.neutral_words(x[k])
    if moved is not None:
        _CL_MOVED[book] = moved               # closing lines only (never in the payload): the feed's line while a regrade is due
    # feed errors / sources reach members in words only - no host, port, driver or URL text (2026-10-13 audit)
    out = {"book": book, "updated": b["at"], "error": member_source_note(b["error"]), "rows": rows, "total": len(b["rows"]),
           "version": picklog.MODEL_VERSION}
    if book == "prizepicks":
        out["feed"] = {k: b.get(k) for k in ("state", "at", "checked_at", "lines", "ingested_at")}
        # where this read came from, as an explicit flag (2026-10-13 audit: the page tested the source text for "direct",
        # which the fallback's own text contains - "direct read failed" - and dropped "via the scraper's copy")
        src = b.get("source")
        out["feed"].update(error=member_source_note(b.get("error")), via_scraper=bool(src) and src != prizepicks.DIRECT_SOURCE,
                           source=None if not src else "PrizePicks (direct)" if src == prizepicks.DIRECT_SOURCE
                           else "PrizePicks via the scraper's copy")
    return out


def role_benched(pb):
    """The player is on his team's BO3.gg page as benched (status 2; player_block["benched"]): no role tag (display only)."""
    nick = str((pb.get("player") or {}).get("nick") or "").lower()
    return bool(nick) and nick in {str(b or "").lower() for b in pb.get("benched") or ()}


# av-cs2-1 availability hold (owner 2026-11-09: "every projection accounts for ... whether a player is playing or not"):
# a player his own team's BO3.gg page lists as benched (status 2) - not a stand-in, graded for that same team - is not in
# the lineup: the line shows no side, letter or stake (board row hidden, card "No grade" with this fact), nothing is
# logged. Not a projection factor; players who play are untouched. A failed team-page read leaves the benched list empty,
# so a BO3.gg blip never holds anyone (missing data never hides a healthy player).
AVAIL_HOLD_REASON = "Not in the team's current lineup"
AVAIL_HOLD_VERSION = "av-cs2-1"


def benched_hold(pb):
    """True when the graded player is benched (BO3.gg status 2) on the team he is graded for."""
    pb = pb or {}
    if not role_benched(pb) or pb.get("is_standin") or pb.get("standin_for"):
        return False
    pf, prof = pb.get("playing_for"), pb.get("profile_team")
    return pf is None or str(pf).strip().lower() == str(prof or "").strip().lower() or comparison._team_same(pf, prof) is True


def avail_hold_row(r, pb, now=None):
    """The board's stored row for a held line: no side (every member surface keys on it), the line's identity kept so
    a moved line or a new pass regrades it; the hold lifts on the next regrade once BO3.gg lists him active."""
    return {"at": now or time.time(), "graded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "state": "HELD",
            "held": AVAIL_HOLD_VERSION, "reason": AVAIL_HOLD_REASON, "graded_line": r.get("line"),
            "graded_model": picklog.MODEL_VERSION, "book": r.get("book") or "underdog",
            "nick": (pb.get("player") or {}).get("nick"), "player_id": (pb.get("player") or {}).get("id"),
            "team_name": pb.get("playing_for") or pb.get("current_team"),
            "graded_sides": {"under": r.get("under_available"), "over": r.get("over_available")}}


def withhold_availability(res):
    """A member card for a held player (av-cs2-1): no projection, chance, letter, side or stake; the plain fact shows as the
    card's reason (the card's "No grade" headline). Returns res."""
    g = res.get("grade") or {}
    res["grade"] = dict({k: g[k] for k in _OUTAGE_GRADE_KEYS if k in g}, status="NO GRADE", held=AVAIL_HOLD_VERSION,
                        reason=AVAIL_HOLD_REASON)
    res["verdict"] = {"side": None, "p": None, "grade": None, "units": 0.0, "state": "HELD", "held": AVAIL_HOLD_VERSION,
                      "kept_from_board": False, "stale": False, "temporary": False, "reason": AVAIL_HOLD_REASON}
    res["ladder"] = []
    res["simulation"] = None
    res["dist_view"] = None
    res["comparison"] = {"error": "no line comparison: this player is not in the team's current lineup"}
    res.pop("hltv_outage", None)
    fg = res.get("form_gap")
    if isinstance(fg, dict):
        res["form_gap"] = {k: v for k, v in fg.items() if k not in ("projection", "gap")}
    return res


def card_role_label(res):
    """The card's role tag (sets and returns res["role_label"]): the same inputs, in the same order, as its board row
    (board_payload: nick, team_name = playing_for or current_team, own_teams, benched, the stat-role entry) - one text on
    the board and the card. Display only; None = no role."""
    pb = res.get("player_block") or {}
    nick, tn, bn = (pb.get("player") or {}).get("nick"), pb.get("playing_for") or pb.get("current_team"), role_benched(pb)
    own = [t for t in (pb.get("profile_team"), pb.get("current_team")) if t]
    res["role_label"] = role_display.cs2_label(nick, tn, own, bn, cs2_roles.card_role(nick, tn, benched=bn, facts=True))
    return res["role_label"]


KNOWN_AWP = {"zywoo", "m0nesy", "sh1ro", "broky", "w0nderful", "torzsi", "woro2k", "hallzerk", "s1mple", "device", "jame",
             "molodoy", "910", "ultimate"}
AWP_BOARD_HS = 35          # 3-month HS% under this = an AWPer for the slip builder (riflers sit around 45-60%)
RIFLE_BOARD_HS = 42        # and 42%+ with BO3.gg not calling him an AWPer = a rifler


def awp_role(nick, g, hs_pct, team=None):
    """(True / False / None, source). HLTV's real AWP kill share first (weapon stats, last 90 days),
    then Liquipedia's role listing, BO3.gg's body-shot kill rate, the known list, then HS%."""
    lp, src = roles.awp_role(nick, team)            # HLTV AWP share, then Liquipedia (roles.py)
    # a stand-in / just-moved player's role rows carry his own team: retry with it, as the card's gate does
    # (cs2_scout.hltv_first_gates, 2026-10-21 audit no 24) so the chip and the HS stake rule agree
    for own in dict.fromkeys(t for t in (g.get("own_teams") or ()) if t and t != team):
        if lp is not None:
            break
        lp, src = roles.awp_role(nick, own)
    if lp is not None:
        return lp, src
    snip = g.get("snip")
    if snip == 100:
        return True, cs2_source.label() + ": " + (g.get("awp_note") or "AWPer")
    if (nick or "").lower() in KNOWN_AWP:
        return True, "known AWPer list"
    if hs_pct is not None and hs_pct < AWP_BOARD_HS:
        return True, f"HS% {hs_pct:.0f} (3 months) - AWPer range"
    if snip == 0:
        return False, cs2_source.label() + ": " + (g.get("awp_note") or "rifler")
    if hs_pct is not None and hs_pct >= RIFLE_BOARD_HS:
        return False, f"HS% {hs_pct:.0f} (3 months) - rifler range"
    return None, "unknown"

SAME_RESULT_CAP = 3.0   # units (on the 0.5-3U scale), all bets that need the same team to do well / badly in one match


def card_side_unavailable(side, less_av, more_av):
    """True when the card's Grader side is one the platform feed STATES is not offered for this exact line (feed_less_available:
    None = not stated, read as offered). Less as before; More added by Codex decision 4 (2026-12-03): the grader stakes a More
    without reading the feed's More side (grader.py frozen), so the card must not show that stake as a pick."""
    return (side == "Less" and less_av is False) or (side == "More" and more_av is False)


SIDE_GONE = "Unavailable—side no longer offered"      # a kept (stale) grade whose side the feed dropped
SIDE_NOT_OFFERED = "Unavailable—side not offered"     # a current grade leaning to a side the feed does not offer


def side_unavailable(r):
    """The member-facing label when the platform feed does not offer the row's side for this exact line (2026-10-15 owner:
    a retained PrizePicks Under that is no longer offered must say so - 0U alone does not explain availability), else
    None. The row keeps its grade for evaluation; it is excluded from recommendations, copying and slips."""
    side = r.get("side")
    k = "under" if side == "Less" else "over" if side == "More" else None
    if k is None or r.get(f"{k}_available") is not False:
        return None
    gs = r.get("graded_sides")
    if isinstance(gs, dict):                  # offered when graded, dropped since: no longer offered
        return SIDE_GONE if gs.get(k) is not False else SIDE_NOT_OFFERED
    return SIDE_GONE if r.get("hltv_retry") else SIDE_NOT_OFFERED   # a grade from before graded_sides was recorded


def _cap_team_key(rows):
    """CS2_CAP_UNMAPPED_TEAM=1 (audit 2026-11-28, default off): Underdog gives team '' when an appearance's team id matches
    neither side of the game, and the cap grouped every such row together - across BOTH teams of a match - and never with
    its real teammates. An empty feed team is resolved through the graded team (team_name): the feed team of a mapped row of
    the same match with that graded team, else the graded team itself, else the row alone (never pooled with strangers)."""
    feed = {}
    for r in rows:
        if r.get("team") and r.get("team_name"):
            feed.setdefault((r.get("matchup"), r.get("start"), r["team_name"]), r["team"])

    def key(r):
        if r.get("team"):
            return r["team"]
        tn = r.get("team_name")
        if tn:
            return feed.get((r.get("matchup"), r.get("start"), tn)) or ("graded team", tn)
        return ("unmapped row", r.get("id") or id(r))
    return key


def _eligible_cap_enabled():
    # The retired display-only stake floor is incompatible with binding holds.
    return not units_all.enabled() and os.environ.get("CS2_CAP_ELIGIBLE_ONLY", "1").strip() == "1"


def _cap_same_result(rows):
    """Bets on several players of one team, same side, in one match are one bet on that match's result
    (an upset or an overtime sinks them all). Their units together are capped at SAME_RESULT_CAP.
    Real lines Oct 2-6: total +15.75U on 236U staked -> +13.85U on 151U, worst day -6.8U -> -0.4U.
    The cap really holds (2026-10-11 fix: rounding to the nearest quarter and the 0.5U floor pushed groups to 3.25-4.5U):
    stakes scale to the cap in quarter units, then the largest stakes give back 0.25U at a time (lowest chance first)
    until the group fits; stakes never go under 0.5U, so when even 0.5U each is too much only the highest-chance
    picks keep 0.5U and the rest become 0-unit Leans ('same-match cap')."""
    groups = {}
    team_of = _cap_team_key(rows) if os.environ.get("CS2_CAP_UNMAPPED_TEAM", "0").strip() == "1" else (lambda r: r.get("team"))
    # Check for a shared matchup risk before filtering out held kills. The
    # headshots still inherit that kill estimate even when kills have no stake.
    eligible_only = _eligible_cap_enabled()
    if eligible_only:
        from cs2_match_context import common_exposure, exposure_key
        from workspace_api import _role_held
        holds = letter_containment.state("cs2")
        risks = common_exposure(rows, SIDE_NOT_OFFERED)
    for r in rows:
        if (r.get("units") or 0) > 0 and not r.get("unavailable"):   # a side no longer offered is no current bet
            if eligible_only and (not units_all.approved(r) or not r.get("side") or r.get("state") == "SCOUT"
                                  or _role_held(r) or letter_containment.held(holds, r.get("prop"))):
                # board_payload owns these copies. Preserve the original amount
                # for forecast identity checks and leave the saved pick unchanged.
                r.setdefault("units_full", r["units"])
                r["units"] = 0.0
                if "units_model" in r:
                    r["units_model"] = 0.0
                r["exposure_hold"] = r.get("stake_reason") or "This pick is held on the current board."
                continue
            if (eligible_only and r.get("scope") == "12" and r.get("prop") in ("kills", "hs")
                    and risks.get(exposure_key(r)) == r["side"]):
                r.setdefault("units_full", r["units"])
                r["units"] = 0.0
                if "units_model" in r:
                    r["units_model"] = 0.0
                direction = "Under" if r["side"] == "Less" else "Over"
                r["stake_reason"] = (f"All 10 players lean {direction} on kills for Maps 1–2. "
                                     "One change in match length could affect every pick.")
                r["exposure_hold"] = r["stake_reason"]
                continue
            groups.setdefault((r.get("matchup"), r.get("start"), team_of(r), r.get("side")), []).append(r)
    q = 0.25
    for lst in groups.values():
        tot = sum(r["units"] for r in lst)
        if tot <= SAME_RESULT_CAP + 1e-9:
            continue
        f = SAME_RESULT_CAP / tot
        for r in lst:
            r["units_full"] = r["units"]
            r["units"] = max(0.5, round(r["units"] * f / q) * q)        # quarter units, never below 0.5U
            r["cap_n"] = len(lst)
        # highest chance first; ties by name so the same board always gives the same stakes
        order = sorted(lst, key=lambda r: (-(r.get("p") or 0), str(r.get("nick") or r.get("player") or "")))
        keep = int(SAME_RESULT_CAP // 0.5)
        for r in order[keep:]:                 # even 0.5U each is over the cap: the lowest-chance picks drop to 0U
            r["units"] = 0.0
            r["grade"] = "LEAN"                # the verdict's legacy grade (logged forecasts / slips unchanged)
            r["reason"] = f"0 units: same-match cap ({len(lst)} bets on this team) - {r.get('reason') or ''}".rstrip(" -")
            if r.get("model_grade") in grade_display.LETTERS:      # display gd-1: the grade the chance earns stays
                r["stake_reason"] = f"same-match exposure cap ({len(lst)} bets on this team)"
        while sum(x["units"] for x in lst) > SAME_RESULT_CAP + 1e-9:
            big = [x for x in order[::-1] if x["units"] > 0.5]       # lowest chance first among the largest stakes
            if not big:
                break
            top = max(x["units"] for x in big)
            next(x for x in big if x["units"] == top)["units"] -= q


def cap_reason_text(reasons, cap_n=None):
    """'stand-in; same-match cap (4 bets on this team)' - None when nothing capped the stake."""
    parts = list(reasons or [])
    if cap_n:
        parts.append(f"same-match cap ({cap_n} bets on this team)")
    return "; ".join(parts) or None


_WARN_START = ("HLTV database unreachable", "HLTV database not connected", "Grading resumes", "Projection from the older model",
               "Projection from BO3.gg history", "Provisional", "FORM FIGHT", "TAPE FIGHT", "No upcoming match")


def has_warning(g):
    """Any member-visible warning flag on this grade (not the kills-cap note, the last-10 display note, a per-map note or
    a plain 'last official map N days ago')."""
    for f in (g or {}).get("flags") or []:
        if f.startswith("SOFT BOOK") and "bookmaker price" in f:
            continue    # a bookmaker quote (Thunderpick / OddsPapi book) is a STAKE RULE (1.5U cap, named by cap_grade), not a
                        # data-quality problem - it no longer marks the line "flagged / open data issue" (2026-10-13)
        if f.startswith(("SOFT BOOK", "NO MARKET")):  # a thin exchange book / no qualified market: still a warning
            return True
        if f.startswith(("Gate C: roster", "VETO UNCERTAINTY")) or (f.startswith("OLD PROJECTION") and "HLTV database unreachable" in f):
            # 2026-10-16: no label on the page, still an open data issue
            return True                                              # (Best plays order, the flagged filter)
        t = _public_flag(f)
        if t and ("caution" in t or "unit size limited" in t or t.startswith(_WARN_START)):
            return True
    return False


def _legacy_cap_words(reason):
    """A board row graded before cap_grade existed: the cap named in its verdict reason ('stake capped: RUST')."""
    m = re.search(r"stake capped: (.+)$", str(reason or ""))
    if not m:
        return []
    w = next((w for k, w in _CAP_WORDS if m.group(1).startswith(k)), None)
    if w:
        return [w]                                   # old wording: the internal flag name
    words = {w for _, w in _CAP_WORDS} | {CAP_WORD_BOOKMAKER}
    return [x for x in m.group(1).split("; ") if x in words]


def stake_caps():
    """The stake limits the card's pills quote, read from the grader itself (2026-10-10 audit: the card said max 0.5U
    for a stand-in and max 1U for a thin market while the grader allowed 1U and 1.5U)."""
    from grader import CONFIG, awp_hs_1_enabled
    # awp_hs_gate: True only while CS2_AWP_HS_LIFT=0 keeps the old "AWPer on a headshot line: 0 units" rule (awp-hs-1)
    return {"standin": 1.0, "market": CONFIG["soft_market_cap"], "tape": CONFIG["tape_fight_cap"], "thin": 1.5,
            "same_result": SAME_RESULT_CAP, "kills_chance": CONFIG["p_cap_kills"], "awp_hs_gate": not awp_hs_1_enabled()}


_BS_CACHE = [0.0, []]
_BS_LOCK = threading.Lock()


def _both_boards():
    """Both platforms' graded rows (a PrizePicks card gets the same-match cap its board applied - 2026-10-11 audit)."""
    rows = list(board_payload()["rows"])
    try:
        rows += board_payload("prizepicks")["rows"]
    except Exception:
        pass
    return rows


def _bs_rows():
    """Both boards' rows at most 5 s old (no board rebuild per member grade). Single-flight: one request rebuilds, the rest
    keep the previous rows (a 700-member rush must not rebuild the board 700 times at once); only the very first build
    makes others wait."""
    ua = units_all.enabled()                       # ua-1: the copy carries the stake flag it was built under (a toggle rebuilds)
    if time.time() - _BS_CACHE[0] > 5 or _BS_CACHE[2:3] not in ([], [ua]):
        if _BS_LOCK.acquire(blocking=not _BS_CACHE[0]):
            try:
                if time.time() - _BS_CACHE[0] > 5 or _BS_CACHE[2:3] not in ([], [ua]):
                    _BS_CACHE[:] = [time.time(), _both_boards(), ua]
            finally:
                _BS_LOCK.release()
    return _BS_CACHE[1]


def feed_less_available(name, prop, scope, line, line_type="standard", book=None, start=None, side="under"):
    """The platform feed's own Under availability for this exact line - the board grades with its row's (2026-10-14: a
    PrizePicks line the feed limits to Over has no Under stake), so a card for the same line must too: one stake per line.
    Platform order as board_stake (the card's own, else Underdog first). None = no platform lists it or the feed doesn't
    say (the grader's line-type rule)."""
    n_ = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())
    st = comparison._ts(start) if start else None
    types = ("standard", "promo") if line_type == "standard" else (line_type,)
    for bk in ((book,) if book else ("underdog", "prizepicks")):
        try:
            rows = (prizepicks.board() if bk == "prizepicks" else underdog.board()).get("rows") or []
        except Exception:
            continue
        hits = [r for r in rows if n_(r.get("player")) == n_(name) and r.get("prop") == prop and (r.get("scope") or "12") == scope
                and not (bk == "underdog" and line_type == "standard" and r.get("alt"))
                and float(r.get("line") or -1) == float(line) and (r.get("odds_type") or "standard") in types
                and (not st or not r.get("start") or not comparison._ts(r["start"])
                     or abs((comparison._ts(r["start"]) - st).total_seconds()) <= comparison.JOIN_START_MIN * 60)]
        if hits:
            vals = {r.get(f"{side}_available") for r in hits}     # side="over": the More side (Codex decision 4, 2026-12-03)
            return vals.pop() if len(vals) == 1 else None
    return None


LOCKED_NOTE = "Match started / locked"


def slip_lock(check, *starts, now=None):
    """A comparison.line_check answer under the ONE slip lock rule (slip_builder.lock_time): the earliest of the leg's
    own start, the graded match's start, the leg's saved lock and the platform's CURRENT listed start of the matched rows
    (a match rescheduled earlier). Past it, a verified / changed line is 'unavailable' - 'Match started / locked' - never
    a copyable line. Adds lock_at (the client keeps it on the leg). Identity is untouched."""
    from slip_builder import _ts
    now = now or datetime.now(timezone.utc)
    ts = [t for t in (_ts(x) for x in list(starts) + [r.get("start") for r in (check or {}).get("rows") or []]) if t is not None]
    out = dict(check or {})
    lk = min(ts) if ts else None
    out["lock_at"] = lk.isoformat(timespec="seconds") if lk else None
    if lk is not None and lk <= now and out.get("status") in ("verified", "changed", "stale"):
        out.update(status="unavailable", note=LOCKED_NOTE, rows=[])
        out.pop("new_line", None)
    return out


SLIP_RETRY = "Could not check the lines right now - try again"


def _slip_side(v):
    v = str(v or "")
    return "Less" if v in ("Less", "Under", "lower", "under") else "More" if v in ("More", "Over", "higher", "over") else None


_SLIP_IDX = {}                                        # book -> ((feed at, rows), {normalized player: [rows]})


def _slip_feed(bk):
    """The platform's cached feed (no network I/O) + its rows by normalized player name, built once per feed refresh and
    shared by every member's check (no lock: a race only builds the same index twice)."""
    b = prizepicks.board() if bk == "prizepicks" else underdog.board()
    rows = b.get("rows") or []
    # the feed's own read identity (2026-10-26 audit: the key held id(rows[0]), but prizepicks.board() hands out fresh row
    # copies on every call, so the PrizePicks index was rebuilt on every member check): last good read, when Grader took it
    # in, the feed state (it sets every row's "stale"), the error and the row count; Underdog hands out its own row objects,
    # so their identity is a valid part of its key (a replaced board is rebuilt even within one "at")
    key = (b.get("at"), b.get("ingested_at"), b.get("state"), b.get("error"), len(rows),
           id(rows[0]) if rows and bk != "prizepicks" else None)
    c = _SLIP_IDX.get(bk)
    if c is None or c[0] != key:
        idx = {}
        for r in rows:
            idx.setdefault(comparison._norm(r.get("player")), []).append(r)
        c = _SLIP_IDX[bk] = (key, idx)
    return b, c[1]


def slip_leg_check(leg, feeds=None, now=None, hit=None):
    """The ONE server rule for a slip leg against the platform feed NOW (2026-10-18 owner: a side that is not offered or
    not confirmed is never accepted - also from a slip saved earlier; closeout2 copyval: this answer decides whether the
    page may write the slip to the clipboard at all). -> None when the exact line is listed with this side offered and
    the match has not started, else {"code", "reason"} with a plain member-facing reason.
    The lock (slip_builder.lock_time rule): the earliest of the leg's own start / graded start / saved lock, the platform's
    CURRENT start of the matched rows, and the graded match start the server itself holds for the leg's row and for the
    matched rows (BOARD - not only the page's word). feeds: {book: board()} shared by one request's legs (cached boards:
    no network I/O, no lock held while checking)."""
    from slip_builder import _ts
    now = now or datetime.now(timezone.utc)
    side, book = _slip_side(leg.get("side")), leg.get("book")
    if side is None:
        return {"code": "side", "reason": "Side not offered"}
    try:
        line = float(leg.get("line"))
    except (TypeError, ValueError):
        return {"code": "gone", "reason": "Line not on the platform now"}
    g0 = BOARD.get(str(leg.get("row_id"))) if leg.get("row_id") else None
    own = [t for t in (_ts(x) for x in (leg.get("start"), leg.get("match_start"), leg.get("lock_at"),
                                         (g0 or {}).get("match_start"))) if t is not None]
    if own and min(own) <= now:
        return {"code": "locked", "reason": "Match started"}
    feeds = {} if feeds is None else feeds
    lt = leg.get("line_type") or "standard"
    found = []
    for bk in ((book,) if book in ("underdog", "prizepicks") else ("underdog", "prizepicks")):
        try:
            if bk not in feeds:
                feeds[bk] = _slip_feed(bk)
            fb, idx = feeds[bk]
            # only this player's rows (line_check matches by exact normalized name here: no provider-id map) - the
            # same answer as the whole feed without scanning ~2,000 rows per leg (a feed error reads "try again" either
            # way: line_check's failed and stale both map to SLIP_RETRY below)
            sub = dict(fb, rows=idx.get(comparison._norm(leg.get("nick")), []))
            check = comparison.line_check(sub, leg.get("nick"), leg.get("prop"), leg.get("scope") or "12", line,
                                          team=leg.get("team"), start=leg.get("start"), opponent=leg.get("opponent"),
                                          book=bk, odds_type=lt, side=side, now=now)
        except Exception:
            found.append((3, "retry", SLIP_RETRY))
            continue
        graded = [(BOARD.get(str(r.get("id"))) or {}).get("match_start") for r in check.get("rows") or [] if r.get("id")]
        check = slip_lock(check, leg.get("start"), leg.get("match_start"), leg.get("lock_at"), *graded, now=now)
        st, note = check.get("status"), check.get("note") or ""
        if st == "verified":
            if hit is not None:                   # PP_OPEN_LINK: the feed rows this verified leg matched (their ids)
                same = [r for r in check.get("rows") or [] if r.get("line") == line
                        and ((not r.get("alt")) if _lt_norm(lt) == "standard" else r.get("odds_type") == lt)]
                hit.update(book=bk, rows=[{"id": r.get("id"), "odds_type": r.get("odds_type"), "line": r.get("line")} for r in same])
            return None
        if note == LOCKED_NOTE:
            found.append((0, "locked", "Match started"))
        elif st == "changed" and check.get("new_line") is not None:
            nl = float(check["new_line"])
            found.append((1, "moved", f"Line moved to {int(nl) if nl.is_integer() else nl}"))
        elif st == "unavailable" and check.get("rows"):
            found.append((2, "side", "Side not offered"))
        elif st in ("failed", "stale") and note.startswith("Regrade"):
            found.append((4, "regrade", "Regrade this pick with its team and match start"))
        elif st in ("failed", "stale"):
            found.append((3, "retry", SLIP_RETRY))          # feed down / not fresh: never confirmed, never copied
        else:                                               # no line for it / two players fit
            found.append((5, "gone", "Line not on the platform now"))
    if not found:
        return {"code": "gone", "reason": "Line not on the platform now"}
    _, code, reason = min(found)
    return {"code": code, "reason": reason}


def _leg_label(leg):
    side = _slip_side(leg.get("side"))
    return f"{leg.get('nick')} {'Over' if side == 'More' else 'Under' if side == 'Less' else ''} {leg.get('line')}".replace("  ", " ")


def slip_leg_problem(leg, feeds=None, now=None):
    """slip_leg_check as one line: '<nick> <Over/Under> <line>: <reason>' (None = the leg is up)."""
    c = slip_leg_check(leg, feeds, now)
    return None if c is None else f"{_leg_label(leg)}: {c['reason']}"


def _pp_leg(leg, hit):
    """One verified PrizePicks leg -> its link leg, from the feed row(s) the check matched: the leg's own row id when it is
    one of them, else exactly one projection, else a standard (not promo) one when exactly one; two that still fit = no
    link (never a guess)."""
    rows = [r for r in (hit or {}).get("rows") or [] if pplink.projection_id(r.get("id"))]
    if (hit or {}).get("book") != "prizepicks" or not rows:
        return None
    ids = {pplink.projection_id(r["id"]) for r in rows}
    own = pplink.projection_id(leg.get("row_id"))
    if own and own in ids:                             # the row the member picked (e.g. a promo at a standard's line)
        rows = [r for r in rows if pplink.projection_id(r["id"]) == own]
    elif len(ids) > 1:
        rows = [r for r in rows if (r.get("odds_type") or "standard") == "standard"]
        if len({pplink.projection_id(r["id"]) for r in rows}) != 1:
            return None
    r = rows[0]
    return {"projection_id": pplink.projection_id(r["id"]), "side": _slip_side(leg.get("side")), "line": r.get("line"),
            "odds_type": r.get("odds_type") or leg.get("line_type") or "standard", "book": "prizepicks"}


def studio_open_link(rec, feed):
    """PP_OPEN_LINK, a Slip Studio slip that verify_before_copy just passed: PrizePicks -> {"pp_url"} (each leg's row id is
    the projection id - verify matched it to the current graded row - and must still be a row of the current feed) or
    {"pp_reason"}; Underdog -> {"open_url": the pick'em home} (no pre-fill). No I/O: the feed is the one verify read."""
    book = rec.get("book") or "underdog"
    if book == "underdog":
        # each leg's own line (2026-10-29): its row id must still be a row of the feed verify read, at the same line
        live = {str(r.get("id")): r for r in (feed or {}).get("rows") or [] if r.get("id")}
        lk = []
        for l in rec.get("legs") or []:
            r = live.get(str(l.get("row_id")))
            ok = r is not None and (l.get("book") or "underdog") == "underdog" and r.get("line") == l.get("line")
            lk.append(ud_row_link(l.get("row_id")) if ok else None)
        return dict({"open_url": pplink.UD_HOME}, **ud_legs_open(lk))
    if book != "prizepicks":
        return {}
    legs = rec.get("legs") or []
    live = {str(r.get("id")): r for r in (feed or {}).get("rows") or [] if str(r.get("id") or "").startswith("pp:")}
    pl = []
    for l in legs:
        r = live.get(str(l.get("row_id")))
        if r is None or (l.get("book") or "underdog") != "prizepicks":
            return {"pp_reason": "PrizePicks' id for a pick on this slip is not known - copy the slip instead"}
        pl.append({"row_id": l.get("row_id"), "side": l.get("side"), "line": r.get("line"),
                   "odds_type": r.get("odds_type") or l.get("market_type"), "book": "prizepicks"})
    url, why = pplink.pp_link(pl)
    return {"pp_url": url} if url else {"pp_reason": why}


def ud_row_link(row_id):
    """PP_OPEN_LINK: Underdog's link to the market screen of one CURRENT Underdog line (its line id = the board row id),
    from the ids the last board read carried (underdog.ud_ids) - None when that line is not on the board now."""
    t = underdog.ud_ids(row_id)
    return pplink.ud_link(*t) if t else None


def _ud_leg(leg, hit):
    """One verified Underdog leg -> its line's link: the leg's own row (line id) when it is one the check matched, else
    exactly one matched row; two that still fit = no link (never a guess)."""
    if (hit or {}).get("book") != "underdog":
        return None
    ids = [str(r.get("id")) for r in hit.get("rows") or [] if r.get("id")]
    own = str(leg.get("row_id") or "")
    rid = own if own and own in ids else ids[0] if len(set(ids)) == 1 else None
    return ud_row_link(rid) if rid else None


def ud_legs_open(links):
    """[link or None per leg] -> {"legs_open": links} when at least one leg has one, else {} (the answer stays as it was)."""
    return {"legs_open": list(links)} if any(links) else {}


def with_ud_links(payload):
    """PP_OPEN_LINK: the Underdog board answer with each row's "ud_app_link" (rows are copied - the shared board, the
    shadow logs and Studio records never carry it)."""
    rows = []
    for r in payload.get("rows") or []:
        lk = ud_row_link(r.get("id")) if (r.get("book") or "underdog") == "underdog" else None
        rows.append(dict(r, ud_app_link=lk) if lk else r)
    return dict(payload, rows=rows)


def _ud_live():
    """The current Underdog feed rows by line id (cached board: no network I/O)."""
    return {str(r.get("id")): r for r in (underdog.board().get("rows") or []) if r.get("id")}


def tail_visible(rec, tail, live, now=None):
    """PP_OPEN_LINK owner tail link of one Studio slip -> the url members may open, or None: an Underdog slip, the link
    attached to exactly these lines (signature), still a valid share link, no leg's match started (the one lock rule), and
    every leg still on Underdog's board at its line with its side offered."""
    import ud_tails
    from slip_builder import lock_time
    if not rec or not tail or (rec.get("book") or "underdog") != "underdog" or (rec.get("status") or "live") != "live":
        return None
    if tail.get("sig") != ud_tails.leg_sig(rec) or pplink.tail_share_id(tail.get("url"))[0] != tail.get("url"):
        return None
    now = now or datetime.now(timezone.utc)
    legs = rec.get("legs") or []
    if not legs:
        return None
    for l in legs:
        r = live.get(str(l.get("row_id")))
        if r is None or r.get("alt") or r.get("line") != l.get("line") or _started(r.get("start"), now):
            return None
        lk = lock_time({"start": l.get("start"), "match_start": l.get("match_start")})
        lk2 = lock_time({"start": r.get("start"), "match_start": (BOARD.get(str(r.get("id"))) or {}).get("match_start")})
        if any(x is not None and x <= now for x in (lk, lk2)):
            return None
        if (r.get("over_available") if l.get("side") == "More" else r.get("under_available")) is False:
            return None
    return tail["url"]


def studio_tail_annotate(b):
    """PP_OPEN_LINK: a Studio batch answer with "tail_url" on each slip whose owner tail link is still showable."""
    if not PP_OPEN_LINK or not b:
        return b
    import ud_tails
    tails = ud_tails.all_tails()
    mine = [s_ for xs in (b.get("slips") or {}).values() for s_ in xs or [] if s_.get("slip_id") in tails]
    if mine:
        live = _ud_live()
        for s_ in mine:
            u_ = tail_visible(s_, tails[s_["slip_id"]], live)
            if u_:
                s_["tail_url"] = u_
    return b


_TAIL_LEG = ("nick", "player", "side", "line", "prop", "scope", "market_type", "grade", "p", "team", "opponent", "start",
             "match_start", "lock_at", "row_id", "book")


def studio_tails_payload():
    """Members: the owner's Underdog slips with a showable tail link (legs as stored, display fields only)."""
    import slip_builder
    import ud_tails
    tails, out = ud_tails.all_tails(), []
    live = _ud_live() if tails else {}
    for sid_, t in sorted(tails.items(), key=lambda kv: kv[1].get("at") or "", reverse=True):
        rec = slip_builder.get_slip(sid_)
        if not rec or not rec.get("batch_id"):
            continue
        dead = slip_builder.slip_status(rec["batch_id"], sid_)
        u_ = None if dead else tail_visible(rec, t, live)
        if u_:
            out.append({"slip_id": sid_, "book": "underdog", "n": len(rec.get("legs") or []), "all_hit": rec.get("all_hit"),
                        "legs": [{k: l.get(k) for k in _TAIL_LEG} for l in rec.get("legs") or []], "tail_url": u_})
    return {"slips": out}


def admin_ud_tail(form):
    """POST /admin/ud_tail (admin token): slip_id + url attaches an Underdog share link; clear=1 removes it."""
    import slip_builder
    import ud_tails
    sid_ = str(form.get("slip_id") or "").strip()
    if not _SLIP_RE.match(sid_):
        return 400, {"error": "slip_id must be a stored Studio slip id"}
    if form.get("clear") == "1":
        return 200, {"ok": True, "removed": ud_tails.detach(sid_)}
    rec = slip_builder.get_slip(sid_)
    if not rec:
        return 404, {"error": "unknown slip"}
    ent, why = ud_tails.attach(rec, form.get("url"))
    if not ent:
        return 400, {"error": why}
    return 200, {"ok": True, "slip_id": sid_, "share_id": ent["share_id"], "url": ent["url"],
                 "showing": bool(tail_visible(dict(rec, status="live"), ent, _ud_live()))}


def admin_ud_tails_page(token):
    import html as _h
    import ud_tails
    rows = "".join(f"<tr><td>{_h.escape(k)}</td><td>{_h.escape(v.get('share_id') or '')}</td><td>{_h.escape(v.get('at') or '')}</td></tr>"
                   for k, v in sorted(ud_tails.all_tails().items()))
    t = _h.escape(token or "", quote=True)
    leg_txt = lambda l: f"{l.get('nick') or l.get('player')} {'Higher' if l.get('side') == 'More' else 'Lower'} {l.get('line')}"
    try:                                           # the newest Underdog Studio slips, so the owner can pick the id
        import slip_builder
        with slip_builder._db() as con:
            rec_ = [json.loads(r[0]) for r in con.execute("SELECT record FROM slips ORDER BY created_at DESC LIMIT 40")]
        recent = "".join(f"<tr><td><code>{_h.escape(r_.get('slip_id') or '')}</code></td>"
                         f"<td>{_h.escape(' / '.join(leg_txt(l) for l in r_.get('legs') or []))}</td></tr>"
                         for r_ in rec_ if (r_.get("book") or "underdog") == "underdog")
    except Exception:
        recent = ""
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Underdog tail links</title>"
            "<body style='font-family:system-ui;max-width:760px;margin:20px auto;padding:0 16px'><h2>Underdog tail links</h2>"
            "<p>Paste the share link of the Underdog entry you made for a Slip Studio slip. Members see &ldquo;Tail on Underdog&rdquo; on it "
            "until any leg's match starts or a line on it changes.</p>"
            f"<form method=post action='/admin/ud_tail'><input type=hidden name=token value='{t}'>"
            "<p><label>Slip id <input name=slip_id required style='width:100%'></label></p>"
            f"<p><label>Underdog share link <input name=url type=url maxlength={pplink.TAIL_MAX} style='width:100%'></label></p>"
            "<p><label><input type=checkbox name=clear value=1> Remove the link from this slip</label></p><button>Save</button></form>"
            f"<h3>Attached</h3><table border=1 cellpadding=4><tr><th>Slip</th><th>Share id</th><th>Attached</th></tr>{rows}</table>"
            f"<h3>Newest Underdog Studio slips</h3><table border=1 cellpadding=4><tr><th>Slip id</th><th>Legs</th></tr>{recent}</table></body>")


def slip_line_advantages(legs):
    """Read-only easier-line suggestions, from cached CS2 boards. No grade writes,
    provider requests, implicit platform switch, or relaxation of copy checks."""
    try:
        import line_advantage_live
        rows = _bs_rows()
        wanted = {(l.get("book"), l.get("row_id")) for l in legs
                  if isinstance(l.get("book"), str) and isinstance(l.get("row_id"), str)}
        identities = {(r.get("player_id"), r.get("match_id"), r.get("prop"), r.get("scope"))
                      for r in rows if (r.get("book"), r.get("id")) in wanted}
        if not identities:
            return []
        selected = [r for r in rows if (r.get("player_id"), r.get("match_id"), r.get("prop"), r.get("scope")) in identities]
        feeds = {bk: _slip_feed(bk)[0] for bk in ("underdog", "prizepicks")}
        return line_advantage_live.recommendations(legs, selected, feeds, datetime.now(timezone.utc))
    except Exception:
        return []                           # missing comparison never means "best line"


def slip_check(d, link=False):
    """Every rule a copied slip must pass on the server BEFORE the page writes it to the clipboard (closeout2 copyval,
    owner: validation first, the clipboard only on the server's OK): each leg (slip_leg_check incl. the lock rule), one
    platform per slip, at least 2 picks, and the platform's published entry rules (platform_rules.entry_check).
    -> {"ok", "legs": [member-facing lines], "problems": [{leg, nick, code, reason}]}.
    Bounded: <= 6 legs, each platform's cached feed read once per request, no lock held, no network I/O."""
    legs = d["legs"]
    feeds, out, hits = {}, [], []
    for i, l in enumerate(legs):
        hits.append({})
        c = slip_leg_check(l, feeds, hit=hits[-1]) if link else slip_leg_check(l, feeds)
        if c:
            out.append(dict(c, leg=i, nick=l.get("nick"), text=f"{_leg_label(l)}: {c['reason']}"))
    books_ = {str(l.get("book")) for l in legs if l.get("book")}     # a crafted non-string book: a refusal, never a 500
    if len(books_) > 1 or (books_ and d.get("book") in ("underdog", "prizepicks") and books_ != {d.get("book")}):
        names = sorted({"prizepicks": "PrizePicks", "underdog": "Underdog"}.get(str(b), str(b)) for b in books_ | (
            {d.get("book")} if d.get("book") in ("underdog", "prizepicks") else set()))
        out.append({"leg": None, "code": "platforms", "text": "One platform per slip - these picks are on " + " and ".join(names)})
    if len(legs) < 2:
        out.append({"leg": None, "code": "size", "text": "Entries need at least 2 picks"})
    if not out:                                        # 2026-10-23: the platform's published entry rules (platform_rules.py)
        ec = platform_rules.entry_check(legs, d.get("book") if d.get("book") in ("underdog", "prizepicks") else None)
        if ec.get("eligible") is False:
            for r in ec.get("refusals") or []:
                out.append({"leg": None, "code": "entry",
                            "text": "Entries need players from at least 2 different teams" if "different teams" in r else r})
    for x in out:
        x.setdefault("reason", x["text"])
    res = {"ok": not out, "legs": [x["text"] for x in out], "problems": out}
    if link and res["ok"] and d.get("book") == "underdog" and all(l.get("book") == "underdog" for l in legs):
        res["ud_legs"] = [_ud_leg(l, h) for l, h in zip(legs, hits)]      # each line's own Underdog link (or None)
    if link and res["ok"]:
        # PP_OPEN_LINK: the PrizePicks lineup link of THIS checked slip (the ids of the feed rows each leg verified against)
        if d.get("book") != "prizepicks" or any(l.get("book") != "prizepicks" for l in legs):
            res["pp_reason"] = "Only PrizePicks slips open in PrizePicks"
        else:
            pl = [_pp_leg(l, h) for l, h in zip(legs, hits)]
            if any(x is None for x in pl):
                res["pp_reason"] = "PrizePicks' id for a pick on this slip is not known - copy the slip instead"
            else:
                res["pp_url"], why = pplink.pp_link(pl)
                if not res["pp_url"]:
                    res.pop("pp_url")
                    res["pp_reason"] = why
    return res


def board_stake(res, prop, scope, line, line_type="standard", book=None):
    """The same line on the board with its stake cut by the same-match cap: the card shows that stake too (one stake
    per line on the whole site). Only when the board row is this exact pick (side, line, maps, match) and was cut from
    exactly this card's stake - otherwise the card's own stake stands. Returns the verdict (a new dict when capped).
    book: the card's platform; a tuple of platforms (a typed card / Slate line / share link with no platform - 2026-10-13
    audit: those always used Underdog's cap, so a PrizePicks-only line showed another stake than its board) = the first
    platform whose board lists this exact pick decides, Underdog first."""
    v = res.get("verdict") or {}
    if not v.get("side") or not v.get("units"):
        return v
    nick = ((res.get("player_block") or {}).get("player") or {}).get("nick") or ""
    nm = res.get("next_match") or {}
    st, slug = comparison._ts(nm.get("start")), nm.get("slug")
    mid = _card_match_id(res)
    rows = _bs_rows()
    book = book or ("prizepicks" if line_type in ("goblin", "demon") else "underdog")   # the card's own platform
    for bk in ((book,) if isinstance(book, str) else tuple(book)):
        exact = [r for r in rows if (r.get("book") or "underdog") == bk
                 and str(r.get("nick") or r.get("player") or "").lower() == nick.lower() and r.get("prop") == prop
                 and (r.get("scope") or "12") == scope and float(r.get("line") or -1) == float(line) and r.get("side") == v["side"]
                 # audit-1215 #54: a row that names its market type (PrizePicks feed rows do) must be the card's own
                 and (not (r.get("line_type") or r.get("odds_type"))
                      or _lt_norm(r.get("line_type") or r.get("odds_type")) == _lt_norm(line_type))
                 and (st or slug) and same_match(r, slug, st, mid)]
        for r in exact:
            # A hard hold is binding even if a separate card refresh sized the stake differently.
            if r.get("exposure_hold"):
                held = dict(v, units=0.0, stake_reason=r["exposure_hold"])
                if "units_model" in held:
                    held["units_model"] = 0.0
                return held
            ru = units_all.model_units(r)       # ua-1: the board row's stake before the floor (the card floors its own)
            if r.get("cap_n") and r.get("units_full") == v["units"] and ru < r["units_full"]:
                out = dict(v, units=ru, units_full=r["units_full"], cap_n=r["cap_n"],
                           cap_team=r.get("team_name") or r.get("team"))
                if not ru:                      # the cap left no room for this pick: a 0-unit Lean, as on the board
                    out.update(grade="LEAN", reason=r.get("reason") or v.get("reason"))
                    if r.get("stake_reason"):           # display gd-1: the model grade stays, the cap is named
                        out.update(stake_reason=r["stake_reason"])
                return out
        if exact:
            return v                            # this platform lists the pick uncut: its stake stands
    return v


def _lt_norm(x):
    """A line's market type for matching: PrizePicks goblin / demon are their own markets; standard and promo lines grade
    as standard."""
    return x if x in ("goblin", "demon") else "standard"


def kept_board_row(res, prop, scope, line, book=None, line_type="standard", why=None):
    """The Prop Board's saved grade for exactly this pick, or None: same player, match (the match id when both sides know
    it - the platform's listed start can differ from the graded match's start by hours, 2026-10-14 post-deploy check: WBT vs
    ENCE listed 14:00, BO3.gg 12:00; otherwise the start within the join window), platform, stat, maps, line and market
    type, graded at this line, and its side still offered by the platform's feed. Platforms in order (the card's own, else
    Underdog first)."""
    nick = (((res.get("player_block") or {}).get("player") or {}).get("nick") or "").lower()
    nm = res.get("next_match") or {}
    st, slug = comparison._ts(nm.get("start")), nm.get("slug")
    if not nick or not (st or slug):
        return None
    mid = _card_match_id(res)
    try:
        rows_ = _bs_rows()
    except Exception:
        rows_ = _BS_CACHE[1]
    for bk in ((book,) if isinstance(book, str) else tuple(book or ("underdog", "prizepicks"))):
        for r in rows_:
            if not ((r.get("book") or "underdog") == bk and str(r.get("nick") or r.get("player") or "").lower() == nick
                    and r.get("prop") == prop and (r.get("scope") or "12") == scope and float(r.get("line") or -1) == float(line)
                    and _lt_norm(r.get("line_type") or r.get("odds_type")) == _lt_norm(line_type)
                    and r.get("side") and r.get("grade")):
                continue
            try:
                if r.get("graded_line") is None or float(r["graded_line"]) != float(line):
                    continue                      # graded at another line
            except (TypeError, ValueError):
                continue
            if not same_match(r, slug, st, mid):
                continue                          # another match (the id decides, whatever the listed start)
            if (r["side"] == "Less" and r.get("under_available") is False) or (r["side"] == "More" and r.get("over_available") is False):
                if why is not None:               # the feed no longer offers this side: say so (never "no saved grade")
                    why.append(SIDE_GONE)
                continue
            return r
    return None


def _outage_cause(g):
    cs_ = _transient_causes(g or {})
    if "model" in cs_:                    # audit 2026-11-28 switches only (default off)
        return "Live projection unavailable right now"
    return ("HLTV database unreachable right now" if "hltv" in cs_ or not cs_ else
            "Thunderpick lists this match but has no current quote")


def outage_verdict(res, prop, scope, line, v, book=None, line_type="standard"):
    """During an outage (HLTV unreachable, a Thunderpick blip, the performance model's input revision unavailable) the
    card has no grade of its own - its temporary numbers are no forecast (2026-10-14 owner: never a temporary projection or
    a made-up chance presented as a new prediction, never a stake on it). It shows the Prop Board's saved grade only when
    that is for exactly this pick (kept_board_row), with the time it was graded and marked stale; otherwise a
    data-unavailable verdict: no side, chance, grade or stake."""
    if not isinstance(v, dict):
        return v
    why = []
    r = kept_board_row(res, prop, scope, line, book, line_type, why=why)
    if r is not None:
        ds_ = r.get("dstat")
        when = r.get("graded_at") or "an earlier regrade"
        return {"side": r["side"], "p": r.get("p"), "grade": r["grade"], "units": r.get("units") or 0.0,
                **({"units_model": r["units_model"]} if "units_model" in r else {}),        # ua-1: the board row's own pair
                "model_grade": r.get("model_grade"), "stake_reason": r.get("stake_reason"), "available": r.get("available"),
                "units_full": r.get("units_full"), "cap_n": r.get("cap_n"), "cap_team": r.get("team_name") or r.get("team"),
                "state": r.get("state"), "dstat": ds_,
                # the board row's own cap reason + warning marker (board_payload already turned cap_grade / warn into
                # them and popped both - audit 52/57: reading the popped keys dropped them on the outage card)
                "cap_reason": ((r.get("cap_reason") if "cap_reason" in r else cap_reason_text(r.get("cap_grade") or [], r.get("cap_n")))
                               if units_all.staked(r) else None),
                "flagged": (bool(r.get("flagged")) if "flagged" in r
                            else bool((ds_ or [None])[0] in ("verify", "limited") or r.get("warn"))),
                "kept_from_board": True, "stale": True, "unavailable": False, "temporary": False,
                "graded_at": r.get("graded_at"), "kept_book": r.get("book") or "underdog",
                "graded_model": r.get("graded_model"),     # the saved grade's own model version (night/consistency)
                "kept_cause": r.get("retry_cause") if r.get("hltv_retry") else None,
                "reason": f"{_outage_cause(res.get('grade'))} - this is the Prop Board's saved grade of this exact pick from "
                          f"{when} (stale, not a new forecast); regraded when live data is back"}
    if why:                                       # the saved grade is for a side the platform no longer offers
        return {"side": None, "p": None, "grade": None, "units": 0.0, "state": "UNAVAILABLE", "unavailable": True,
                "kept_from_board": False, "stale": False, "temporary": False, "side_unavailable": SIDE_GONE,
                "reason": f"{SIDE_GONE} - the Prop Board's saved grade of this pick is for a side the platform no longer "
                          f"offers; {_outage_cause(res.get('grade'))}, so there is no current grade"}
    return {"side": None, "p": None, "grade": None, "units": 0.0, "state": "UNAVAILABLE", "unavailable": True,
            "kept_from_board": False, "stale": False, "temporary": False,
            "reason": f"{_outage_cause(res.get('grade'))} - no grade for this line until live data is back. The Prop Board has "
                      "no saved grade of this exact pick (player, match, platform, stat, maps, line and market type) to show"}


# what an outage card keeps of its own grade: the line it is for and why it has no grade - never the temporary numbers
_OUTAGE_GRADE_KEYS = ("line", "prop", "scope", "line_type", "flags", "projection_source", "perf_transient", "odds_transient",
                      "odds_transient_reason", "odds_transient_source", "input_revisions")


def withhold_temporary(res):
    """An outage card never shows its temporary projection: the chances, projection, ladder, simulation and line
    comparison all come from the fallback grade, so they are removed (the verdict is outage_verdict's)."""
    g = res.get("grade") or {}
    res["grade"] = dict({k: g[k] for k in _OUTAGE_GRADE_KEYS if k in g}, status="DATA UNAVAILABLE", withheld=True,
                        reason=_outage_cause(g))
    res["ladder"] = []
    res["simulation"] = None
    res["comparison"] = {"error": "no line comparison while live data is unavailable"}
    fg = res.get("form_gap")                  # audit 56: its projection / gap are the temporary grade's lambda
    if isinstance(fg, dict):
        res["form_gap"] = {k: v for k, v in fg.items() if k not in ("projection", "gap")}
    return res


def withhold_shadow(res):
    """sr-bo3-2: a member card for a BO3.gg-route (shadow) grade shows no projection, chance, letter, stake, ladder,
    simulation or line comparison - the line is hidden; the full grade was already logged. Returns res."""
    g = res.get("grade") or {}
    res["grade"] = dict({k: g[k] for k in _OUTAGE_GRADE_KEYS if k in g}, status="NO PROJECTION", withheld=True, shadow=True,
                        reason=grade_display.BO3_SHADOW_REASON)
    res["verdict"] = grade_display.shadow_verdict()
    res["ladder"] = []
    res["simulation"] = None
    res["comparison"] = {"error": "no line comparison: this line has no shown projection"}
    fg = res.get("form_gap")
    if isinstance(fg, dict):
        res["form_gap"] = {k: v for k, v in fg.items() if k not in ("projection", "gap")}
    return res


def outage_info(res, causes):
    """The card's outage notice: the cause(s), the odds note for a Thunderpick blip, and the saved board grade it shows
    (only the exact pick - never another line's grade)."""
    v = res.get("verdict") or {}
    rows = ([{"book": v.get("kept_book"), "line": (res.get("grade") or {}).get("line"), "side": v.get("side"),
              "grade": v.get("grade"), "p": v.get("p"), "units": v.get("units"), "graded_at": v.get("graded_at"),
              "stale": True}] if v.get("kept_from_board") else [])
    return {"rows": rows, "causes": causes, "odds_note": odds_blip_note(res) if "odds" in causes else None,
            "unavailable": bool(v.get("unavailable"))}


# ---------------------------------------------------------------- research tools: moneylines + slip studio (no grading)
# Nothing here feeds or changes a grade. Every member request reads shared in-memory state: moneyline.py keeps one
# background refresher per exchange, the slip studio builds from a graded-board snapshot rebuilt at most every few
# seconds by one thread, and no member request calls an upstream API.
ML_TTL = 30                       # /api/moneylines: one response shared by every member for 30 s


def studio_flag(env=None):
    """The member slip studio is ON (owner 2026-10-12: "rebuild slip selection around portfolio diversity" ... "get it ready",
    after being told the old builder was off pending settled batches). SLIP_STUDIO=0 is the kill switch. The panel itself says
    the diversified builder is still being validated on settled batches."""
    return (os.environ if env is None else env).get("SLIP_STUDIO", "1") != "0"


PP_OPEN_LINK = pplink.enabled()   # "Open in PrizePicks" / "Open Underdog" on checked slips - ON by default since 2026-12-20, PP_OPEN_LINK=0 = off
SLIP_STUDIO = studio_flag()       # on by default (owner 2026-10-12); SLIP_STUDIO=0 turns the endpoints + panel off
STUDIO_BUILDS_PER_MIN = 20        # Build presses per member per minute (a retry with the same idem key is free)
STUDIO_EVENTS_PER_MIN = 40        # verify + event calls per member per minute (its own bucket - never eats build quota)
STUDIO_BODY_MAX = 16 * 1024
POST_MAX = 20000                  # every other POST body (slip log <= 20,000 bytes; the admin closing-line form far less)
SLIP_LOG_PER_MIN = 10             # /api/slip_log entries per member per minute
MC_PER_MIN = 30                   # /api/match_compare requests per member per minute (audit 20; a card asks once per maps / platform)
SEARCH_BO3_PER_MIN = 60           # /api/search lookups that go to BO3.gg (HLTV index down, query not cached) per member a minute
MC_TEAM_MAX = 80                  # longest team / opponent name /api/match_compare accepts
MC_START_AHEAD_D = 21             # latest match start it accepts (days ahead; a past start already projects as today)
STUDIO_CAP_TTL = 5                # /api/slip_studio/capacity: one answer per settings shared by every member for 5 s
SHADOW_LABEL = "Shadow - not a staking recommendation"
MODEL_NOT_VALIDATED = "Model: not validated yet - market baseline shown, no recommendation"
_ML_BLOCK_KEYS = ("available", "prob_a", "bid", "ask", "spread", "bid_size", "ask_size", "depth", "best_depth", "status",
                  "current", "fresh", "market_open", "price_only", "usable", "reason", "source_ts", "received_ts",
                  "team_a_name", "team_b_name", "last_trade", "prob_b_yes", "prob_b_usable", "coherence_gap", "coherence_flag")
RESEARCH = {"matchid_ready": False, "moneyline_started": [], "errors": []}


# ------------------------------------------------------------ LoL data center (lol/center) - backend only, not released
# The server never imports lol (the lol package's isolation rule, lol/tests/test_lol_isolation.py): it starts the worker
# process and reads the files it writes, plus the quote archive read-only. No member page shows any of it.
LOL_CENTER = Path(DATA_DIR) / "lol" / "center"
LOL_SUP = {"proc": None, "starts": 0, "started_at": None, "last_exit": None, "disabled": None}


_LOL_PUB = {"at": 0.0, "on": False}


def lol_public():
    """The owner's release switch for the member LoL page (default off): LOL_PUBLIC=1, or the flag file the admin release
    action writes on the data disk (checked at most every 15 s)."""
    if os.environ.get("LOL_PUBLIC", "0") == "1":
        return True
    if time.time() - _LOL_PUB["at"] > 15:
        _LOL_PUB.update(at=time.time(), on=(LOL_CENTER / "public.flag").exists())
    return _LOL_PUB["on"]
_LOL_MEMBER = {"mtime": None, "body": None, "lock": threading.Lock(), "until": None}   # mtime = (board.json mtime, lc-1 state)
# es-stale-1211: "until" = the epoch at which the earliest still-actionable row of the cached body goes stale (esports_stale.py). The
# body is rebuilt once at that moment (single flight) even when board.json has not changed - the outage case: a stopped worker leaves
# the file as it was, and its rows must stop being actionable on their own source times.
LOL_STAKE_NOTE = "0U: LoL stakes start once LoL picks have a settled record at real lines. The grade is the model's grade for this line."
# ua-1 (owner 2026-11-30 "Every prop, Leans 0.5U"): the stake follows the grade; the worker's own saved stake stays 0 (logs unchanged)
LOL_UNITS_NOTE = "Stake from the grade: " + units_all.CS2_TABLE_TEXT + ". The grade is the model's grade for this line."


def lol_stake_note():
    return LOL_UNITS_NOTE if units_all.enabled() else LOL_STAKE_NOTE


def lol_member_board():
    """The member view of the LoL board (bytes, cached until the worker rewrites board.json): only lines with a saved
    pre-match forecast; no internal ids, admin flags or slip internals. Read-only file access - never imports lol."""
    path = LOL_CENTER / "board.json"
    try:
        mt = (path.stat().st_mtime, letter_containment.key("lol"), units_all.key())   # a containment / ua-1 change rebuilds once
    except OSError:
        return None
    def cached():
        u = _LOL_MEMBER.get("until")
        return _LOL_MEMBER["mtime"] == mt and _LOL_MEMBER["body"] is not None and (u is None or esports_stale.clock() < u)
    if cached():
        return _LOL_MEMBER["body"]
    with _LOL_MEMBER["lock"]:                                   # single flight: concurrent members wait for one rebuild
        if cached():
            return _LOL_MEMBER["body"]
        return _lol_member_rebuild(path, mt)


LOL_SHOWN_S = 5                                   # /api/lol/board's member letters (workspace_lol.shown_board): one build for everybody
LOL_PLATFORM = {"underdog": "Underdog", "prizepicks": "PrizePicks"}
LOL_STAT = {"kills": "Kills", "assists": "Assists", "deaths": "Deaths", "fantasy_points": "Fantasy points"}
LOL_SCOPE_GAMES = {"Map 1": "game 1 only", "Maps 1-2": "games 1 and 2 added", "Maps 1-3": "games 1, 2 and 3 added"}


def _lol_line_type(platform, odds_type, market):
    """(short label, sentence) for the kind of line - definite facts from the feed only."""
    kind = (market or {}).get("kind")
    if kind == "promotional" or odds_type == "promo":
        return "Promo", "PrizePicks promotional line"
    if platform == "prizepicks" and odds_type == "goblin":
        return "Goblin", "PrizePicks Goblin: an alternate line set below the standard line, with a lower payout"
    if platform == "prizepicks" and odds_type == "demon":
        return "Demon", "PrizePicks Demon: an alternate line set above the standard line, with a higher payout"
    if platform == "underdog" and odds_type not in (None, "balanced"):
        return "Adjusted", f"Underdog {odds_type} line"
    return "Standard", "Standard line"


def _lol_sides(platform, sides):
    """[{side, offered, payout}] - payout is Underdog's per-pick payout modifier, never odds; a side the feed does not
    list as available is not offered."""
    out = []
    for key, name in (("higher", "Over"), ("lower", "Under")):
        s = (sides or {}).get(key) or {}
        if platform == "underdog":
            on = bool(s) and (s.get("status") in (None, "active"))
            out.append({"side": name, "offered": on, "payout": s.get("payout_multiplier") if on else None})
        else:
            out.append({"side": name, "offered": s.get("offered") is True, "payout": None})
    return out


def _lol_key(platform, market_key):
    """An opaque, stable key for one offered line (the internal market key is not shown to members)."""
    return hashlib.sha1(f"{platform}|{market_key}".encode()).hexdigest()[:16]


LOL_SLIP_REASON = {"stake 0U": "LoL stakes are 0U until LoL picks have a settled record at real lines - no slip is suggested until then",
                   "the model's side is not offered": "the pick's side is not offered on that line",
                   "the line offers one side only": "lines that offer one side only are not graded: Grader grades lines that offer both sides",
                   "offered sides not": "the feed does not list the pick's side as offered",
                   "rule not": "the platform's settlement rule for that prop is not on file",
                   "not offered as a slip leg": "that stat is not used in slips",
                   "line scope does not match": "the line's maps do not match the series format",
                   "no stored history": "no stored history for the player"}


def _lol_member_slips(sm):
    """Recommended LoL slips for members (legs by line key), or why there are none - from the worker's summary."""
    out = {}
    for pl, d in (sm.get("platforms") or {}).items():
        reasons = []
        for r, n in (d.get("blocked_by") or {}).items():
            text = next((v for k, v in LOL_SLIP_REASON.items() if r.startswith(k) or k in r), None)
            if text == LOL_SLIP_REASON["stake 0U"] and units_all.enabled():
                text = LOL_SLIP_REASON_UA            # ua-1: picks show a stake; slips still wait for the settled record
            if text and text not in [x["text"] for x in reasons]:
                reasons.append({"text": text, "picks": n})
        n = d.get("upcoming_series", 0)
        if n == 0:
            reasons.append({"text": "no LoL match with lines is still to start", "picks": 0})
        elif n == 1:
            reasons.append({"text": "only one match with lines is still to start, and legs from the same match are never combined "
                                    "(there is no model of how their results move together)", "picks": d.get("upcoming_forecasts", 0)})
        out[LOL_PLATFORM.get(pl, pl)] = {
            "recommended": [{"size": sl.get("size"), "legs": [{"key": _lol_key(pl, lg.get("market_key")), "side": lg.get("side"),
                                                              "line": lg.get("line")} for lg in sl.get("legs") or []],
                             # no entry payout to members (owner rule: no payout / returns figures) - the chance stays
                             "model_chance_all_hit": sl.get("model_chance_all_hit")}
                            for sl in d.get("recommended") or []],
            "why_none": reasons, "upcoming_picks": d.get("upcoming_forecasts", 0)}
    return out


LOL_SLIP_REASON_UA = "no LoL slip is suggested until LoL picks have a settled record at real lines"
LOL_ONE_SIDED = {"over": "Over only", "under": "Under only"}


def _lol_one_sided(platform, sides):
    """lol/center/forecast.one_sided, read here without importing lol (owner 2026-11-06, os-1): "Over only" / "Under only"
    when an Underdog line lists one option only, else None (owner scope "Underdog only": PrizePicks lines keep today's
    grading). Such a line shows its line and price, never a grade."""
    sides = sides if isinstance(sides, dict) else {}
    if platform == "underdog":
        listed = [k for k in ("higher", "lower") if sides.get(k)]
        return LOL_ONE_SIDED["over" if listed[0] == "higher" else "under"] if len(listed) == 1 else None
    return None                 # PrizePicks: unchanged (owner 2026-11-06 "Underdog only")


def lol_one_sided_label(platform, sides, saved=None):
    """The label of a one-sided LoL line: the forecast's own (saved sides) or the current offer's - either one is enough."""
    if platform != "underdog":
        return None
    return LOL_ONE_SIDED.get(saved) or _lol_one_sided(platform, sides)


LOL_ONE_SIDED_NOTE = "{}: Grader grades lines that offer both sides."


def _lol_side_offered(platform, sides, model_side):
    name = {"over": "Over", "under": "Under"}.get(model_side)
    return any(x["side"] == name and x["offered"] for x in _lol_sides(platform, sides))


def _lol_member_rebuild(path, mt):
    try:
        b = json.loads(path.read_text())
    except (OSError, ValueError):
        return _LOL_MEMBER["body"]
    rows, label = [], {}
    now_ts, until, gated = esports_stale.clock(), [], set()             # es-stale-1211: rows whose source / forecast time is too old
    for x in b.get("rows") or []:                               # one match label per series, from both teams' names
        sid = (x.get("link") or {}).get("sid")
        if sid and x.get("team") and x.get("opponent"):
            label.setdefault(sid, " vs ".join(sorted([x["team"], x["opponent"]])))
    for x in b.get("rows") or []:
        f = x.get("forecast")
        if not f or not f.get("current") or x.get("market_type") != "single":
            continue
        inp = f.get("inputs") or {}
        side = "Over" if f.get("model_side") == "over" else "Under"
        sides = _lol_sides(x.get("platform"), x.get("sides"))
        pick_offered = next(s["offered"] for s in sides if s["side"] == side)
        lt, lt_note = _lol_line_type(x.get("platform"), x.get("odds_type"), inp.get("market"))
        rec = inp.get("recent") or {}
        one = lol_one_sided_label(x.get("platform"), x.get("sides"), f.get("one_sided"))
        rows.append({"key": _lol_key(x.get("platform"), x.get("market_key")),
                     "platform": x.get("platform"), "platform_label": LOL_PLATFORM.get(x.get("platform"), x.get("platform")),
                     "player": x.get("player"), "team": x.get("team"), "role": x.get("role"), "opponent": x.get("opponent"),
                     "event": x.get("competition"), "best_of": x.get("best_of"), "start": x.get("series_start"),
                     "match": label.get((x.get("link") or {}).get("sid")) or " vs ".join(sorted(filter(None, [x.get("team"), x.get("opponent")]))),
                     "stat": x.get("stat"), "stat_name": LOL_STAT.get(x.get("stat"), x.get("stat")), "scope": x.get("scope"),
                     "scope_games": LOL_SCOPE_GAMES.get(x.get("scope")), "line_type": lt, "line_type_note": lt_note,
                     "line": x.get("line"), "sides": sides, "projection": f.get("projection"), "median": inp.get("median"),
                     "range80": inp.get("range80"), "recent_games": rec.get("games"), "recent_per_game": rec.get("per_game"),
                     "p_over": f.get("p_over"), "p_under": f.get("p_under"), "p_push": f.get("p_push"),
                     "pick_side": side, "pick": f"{side} {x.get('line')}", "pick_offered": pick_offered,
                     # a side the line does not offer is the model's direction, never a pick: no letter grade
                     "grade": f.get("grade") if pick_offered else None, "units": 0.0, "stake_reason": LOL_STAKE_NOTE,
                     "line_seen": x.get("quote_seen_at"), "line_checked": x.get("quote_checked_at") or x.get("quote_seen_at"),
                     "forecast_at": f.get("at"), "drivers": inp.get("drivers") or [], "not_modelled": inp.get("unknowns") or [],
                     "model_version": str(f.get("model") or "").split(" ")[0] or None, "factors": inp.get("factors"), "team_win": inp.get("team_win")})
        if units_all.enabled():         # ua-1: the stake follows the grade (Lean 0.5U); a side not offered has no pick to stake
            rows[-1].update(stake_reason=LOL_UNITS_NOTE, **({"units": units_all.shown(f.get("units_policy"), f.get("grade")), "units_model": 0.0}
                                                            if pick_offered else {"units": None}))
        if one:         # os-1: the line and its price only - no chance, projection, pick, letter or stake
            side_one = "Over" if one == LOL_ONE_SIDED["over"] else "Under"
            rows[-1].pop("units_model", None)
            rows[-1].update(one_sided=one, pick_side=side_one, pick=f"{side_one} {x.get('line')}", pick_offered=False, grade=None,
                            units=None, stake_reason=LOL_ONE_SIDED_NOTE.format(one), p_over=None, p_under=None, p_push=None,
                            projection=None, median=None, range80=None, drivers=[], factors=None, model_version=None,
                            forecast_at=None)
        q_at = x.get("quote_checked_at") or x.get("quote_seen_at")
        if esports_stale.lol_row_fresh(q_at, b, now_ts):
            until.append(esports_stale.lol_row_until(q_at, b))
        else:           # es-stale-1211: kept as research (true times, chances), never actionable: no letter, no stake, no slip leg
            rows[-1].pop("units_model", None)
            rows[-1].update(grade=None, units=None)
            gated.add(rows[-1]["key"])
        if PP_OPEN_LINK and x.get("platform") == "prizepicks":     # the PrizePicks projection id of the CURRENT offer (lineup link)
            rows[-1]["pp_projection_id"] = pplink.projection_id(x.get("line_id"))
        if PP_OPEN_LINK and x.get("platform") == "underdog":       # Underdog's link to this line's market screen (2026-10-29)
            lk_ = pplink.ud_link(x.get("ud_over_under_id"), x.get("ud_match_id"), x.get("ud_match_type"))
            if lk_:
                rows[-1]["ud_app_link"] = lk_
    tables = []
    for t in b.get("match_tables") or []:
        mk = [m for m in (t.get("markets") or {}).values() if m.get("market_type") == "single"]
        if not mk:
            continue
        teams = sorted({m.get("team") for m in mk if m.get("team")})
        markets = []
        for m in mk:
            lines = []
            for ln in m.get("lines") or []:
                lt, _ = _lol_line_type(ln.get("platform"), ln.get("odds_type"), ln.get("market"))
                one = lol_one_sided_label(ln.get("platform"), ln.get("sides"), ln.get("one_sided"))
                fc = ln.get("projection") is not None and ln.get("current") is not False and not one
                act = esports_stale.lol_row_fresh(ln.get("checked_at"), b, now_ts)        # es-stale-1211: no letter once stale
                if act:
                    until.append(esports_stale.lol_row_until(ln.get("checked_at"), b))
                lines.append({"platform": LOL_PLATFORM.get(ln.get("platform"), ln.get("platform")), "line_type": lt, "line": ln.get("line"),
                              "sides": _lol_sides(ln.get("platform"), ln.get("sides")), "checked": ln.get("checked_at"),
                              "projection": ln.get("projection") if fc else None, "p_over": ln.get("p_over") if fc else None,
                              "p_under": ln.get("p_under") if fc else None,
                              "p_push": ln.get("p_push") if fc else None,
                              "grade": ln.get("grade") if fc and act and _lol_side_offered(ln.get("platform"), ln.get("sides"), ln.get("model_side")) else None,
                              "pick_side": ({"over": "Over", "under": "Under"}.get(ln.get("model_side")) if fc else None),
                              **({"one_sided": one} if one else {})})
            lines.sort(key=lambda z: (z["line"] if z["line"] is not None else 1e9, z["platform"]))
            markets.append({"player": m.get("player"), "team": m.get("team"), "role": m.get("role"), "stat": m.get("stat"),
                            "stat_name": LOL_STAT.get(m.get("stat"), m.get("stat")), "scope": m.get("scope"), "lines": lines})
        markets.sort(key=lambda z: (z["team"] or "", z["player"] or "", z["stat_name"] or ""))
        tables.append({"teams": label.get(t.get("sid")) or " vs ".join(teams), "event": t.get("competition"), "best_of": t.get("best_of"),
                       "start": t.get("start"), "markets": markets})
    tables.sort(key=lambda z: z["start"] or "")
    feeds = {LOL_PLATFORM.get(k, k): v for k, v in (b.get("feeds") or {}).items()}
    slips = _lol_member_slips(b.get("slips_member") or {})
    if gated:           # es-stale-1211: a recommended slip with a leg that is no longer actionable is not offered
        for d in slips.values():
            d["recommended"] = [s for s in d["recommended"] if not any(lg.get("key") in gated for lg in s.get("legs") or [])]
    doc = {"at": b.get("at"), "feeds": feeds, "rows": rows, "match_tables": tables, "stake_note": lol_stake_note(),
           "slips": slips}
    body = json.dumps(letter_containment.lol_member_doc(doc))              # lc-1: held letters read Lean (display only)
    body = grade_display.neutral_words(body).encode()                      # nw-1220: saved factor labels in neutral words
    _LOL_MEMBER.update(mtime=mt, body=body, until=min((u for u in until if u is not None), default=None))
    return body


# Learning cycles (bug sweep 2026-11-06 #18): learning.forever() spawned a child every 15 min without checking a cycle
# already running, and /admin/learning.json?fresh=1 checked STATE['running'] before the thread set it, so two
# `learning.py run --child` processes could run on learning.db together. The server owns ONE non-blocking lock that both
# starters take atomically. (Nothing checks a hash of learning.py any more: the frozen-file pins left the tests in 62fa966b2.)
_LEARNING_SPAWN = threading.Lock()
LEARNING_PEAK_MB = 578                 # 450 MB for the child + 128 MB for bursts (its hourly cm-1 / cm-2 tables read all HLTV rows)
LEARNING_WAIT_S, LEARNING_RETRY_S = 3600, 30


def _learning_os_lock():
    """Non-blocking OS file lock next to learning.db (bug sweep #18 review): a second server process on the same disk
    never starts a cycle beside this one. Released when the file is closed or the process ends. -> open file or None."""
    import learning
    path = Path(learning.DB_PATH).with_name("learning.cycle.lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a+b")
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def _learning_os_unlock(fh):
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        fh.close()                                     # closing releases the lock on every platform


def learning_cycle_once():
    """One learning cycle (learning._cycle_safe: child process, errors recorded) unless one is already running from
    this server or another server process on the same disk, there is no room, or it is another helper job's turn
    (membudget.take_turn). -> True when it ran; learning_forever asks again soon otherwise.
    Known limit: a manual `python learning.py run` takes neither lock."""
    import learning
    import membudget
    if not _LEARNING_SPAWN.acquire(blocking=False):
        return False
    turn = fh = None
    try:
        admission = membudget.worker_headroom(membudget.process_memory(), reserve_mb=LEARNING_PEAK_MB)
        learning.STATE["memory_admission"] = admission
        turn = membudget.take_turn("learning", LEARNING_PEAK_MB, max_wait_s=LEARNING_WAIT_S)
        if turn is None or not admission["allowed"]:
            return False
        fh = _learning_os_lock()                       # after the turn: a waiting cycle never holds up a Dota fit
        if fh is None:
            turn.outcome = "another cycle runs"
            return False
        try:
            learning._cycle_safe(turn)
            if learning.STATE.get("last_error"):
                turn.outcome = "failed"
            if (not learning.STATE.get("last_error") and not (learning.STATE.get("last_child") or {}).get("stopped")
                    and learning.DB_PATH.is_file()):
                try:
                    from forecast_feedback import cs2_cache
                    learning.STATE["quality"] = cs2_cache.capture(learning.DB_PATH)
                except Exception as exc:
                    learning.STATE["quality"] = {"state": "error", "reason": type(exc).__name__}
            return True
        finally:
            _learning_os_unlock(fh)
    finally:
        try:
            if turn is not None:
                turn.release()
        finally:
            _LEARNING_SPAWN.release()


# A calm start (Dec 23, 2026): after each deploy the warm-up, the research index, the pick of the day, the self-audit, the LoL rebuild
# and a learning cycle all began within ten minutes, each at its own peak. Now one after the other; every step also has a longest
# wait, so nothing depends on the one before it. The role averages (cards show them) begin at once as before. SCOUT_QUIET_START=0 = as before.
_STARTED_AT = time.time()


def quiet_start():
    return os.environ.get("SCOUT_QUIET_START", "1") != "0"


def veto_build_in_turn(build):
    """The map-veto table build waits for the other helper jobs, on its own thread; without a turn the last table stays and it is
    asked again. Here and not in veto_serve.py: the text of that file is part of the version of the CS2 comparison on the cards
    (cs2_veto_marginals.version), so any edit there takes the comparison off every card."""
    if getattr(build, "in_turn", False):
        return build

    def run(*a, **k):
        import membudget
        with membudget.job("veto-table", VETO_BUILD_MB, max_wait_s=VETO_WAIT_S, give_up_s=2 * VETO_WAIT_S) as turn:
            if turn is None:
                raise RuntimeError("no room for the build yet")
            return build(*a, **k)
    run.in_turn = True
    return run


VETO_BUILD_MB, VETO_WAIT_S = 200, 1800


def after_start(done, at_most_s):
    """ready() for a start-up job: the warm-up is over, and the step before it is `done` or took its `at_most_s` since the start."""
    def ready():
        if not WARM_START["finished"]:
            return False
        if not quiet_start() or time.time() - _STARTED_AT >= at_most_s:
            return True
        try:
            return bool(done())
        except Exception:                              # noqa: BLE001 - a step that cannot say so only costs its longest wait
            return False
    return ready


def research_index_start(srv, sleep=time.sleep):
    """The research index after the role averages' first round (no new sport for 20 s), three minutes later at the latest."""
    import research_index
    import role_context
    if quiet_start() and os.getenv("SCOUT_ROLE_AVERAGES", "1") == "1":
        have, calm = -1, 0
        for _ in range(36):
            n = len(role_context._CACHE)
            calm = calm + 1 if n and n == have else 0
            have = n
            if calm >= 4:
                break
            sleep(5)
    research_index.run(srv)


LEARNING_FIRST_S = 240


def learning_first_delay_s():
    """The first learning cycle comes when the last finished one is 30 minutes old, four minutes after the start queue at the earliest.
    Counted from that cycle and not from the start (Dec 24, 2026): on a day with many releases every start began the wait anew, and the
    HLTV tables the live CS2 grades read were not renewed for hours. The one-job turn keeps it apart from the LoL rebuild and the Dota pass."""
    import learning
    if not quiet_start():
        return LEARNING_FIRST_S
    try:
        import ops_freshness
        at = ops_freshness.learning_last_cycle_at(learning.DB_PATH)
        left = learning.START_DELAY_S - (time.time() - datetime.fromisoformat(at).timestamp())
    except Exception:                                  # no cycle yet, or its time cannot be read
        left = 0
    return min(max(left, LEARNING_FIRST_S), learning.START_DELAY_S)


def learning_forever():
    """= learning.forever (LEARNING=0 off, a first delay, then every CYCLE_S) through learning_cycle_once."""
    import learning
    if os.environ.get("LEARNING", "1") == "0":
        learning.STATE["disabled"] = True
        return
    time.sleep(learning_first_delay_s())
    said = None
    while True:
        try:
            ran = learning_cycle_once()
        except Exception as e:                         # this thread is the only one that starts cycles: it never ends
            ran, why = False, f"{type(e).__name__}: {str(e)[:400]}"
            learning.STATE["last_error"] = why
            if why != said:                            # the same fault every 30 s is printed once
                traceback.print_exc()
            said = why
        # waiting for its turn or for room: asked again soon, the cycle is late, never left out
        time.sleep(learning.CYCLE_S if ran else LEARNING_RETRY_S)


def learning_http(path, q):
    """learning.http, with the fresh=1 cycle started through the shared lock (a second click, or the timer, while a
    cycle runs starts nothing)."""
    import learning
    if path == "/admin/learning.json" and q.get("fresh") == "1":
        if not _LEARNING_SPAWN.locked():
            threading.Thread(target=learning_cycle_once, daemon=True, name="learning-now").start()
        q = {k: v for k, v in q.items() if k != "fresh"}
    return learning.http(path, q, WEB)


def lol_center_supervise():
    """Keep one LoL data-center worker running (python -m lol.center.worker, low priority); restart it with backoff
    (1 min doubling to 30 min; reset after an hour up). LOL_DATA=0 starts nothing."""
    import subprocess
    if os.environ.get("LOL_DATA", "1") == "0":
        LOL_SUP["disabled"] = "LOL_DATA=0"
        return
    time.sleep(int(os.environ.get("LOL_START_DELAY", "90")))
    backoff = 60
    while True:
        cmd = [sys.executable, "-m", "lol.center.worker"]
        if os.name == "posix" and shutil.which("nice"):
            cmd = ["nice", "-n", "15"] + cmd
        t0, log = time.time(), LOL_CENTER / "worker.log"
        try:
            LOL_CENTER.mkdir(parents=True, exist_ok=True)
            if log.exists() and log.stat().st_size > 5_000_000:
                log.replace(log.with_suffix(".log.1"))
            with open(log, "ab") as fh:
                LOL_SUP["proc"] = subprocess.Popen(cmd, cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=fh,
                                                   creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) if os.name == "nt" else 0)
                LOL_SUP["starts"] += 1
                LOL_SUP["started_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                LOL_SUP["proc"].wait()
            LOL_SUP["last_exit"] = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "code": LOL_SUP["proc"].returncode,
                                    "log_tail": log.read_bytes()[-600:].decode("utf-8", "replace") if log.exists() else ""}
        except Exception as e:
            LOL_SUP["last_exit"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        backoff = 60 if time.time() - t0 > 3600 else min(1800, backoff * 2)
        time.sleep(backoff)


def lol_center_admin(path, q):
    """Admin-only LoL views: the worker's files, and the quote archive (read-only, bounded pages)."""
    def read(name):
        try:
            return json.loads((LOL_CENTER / name).read_text())
        except (OSError, ValueError):
            return None
    if path == "/admin/lol/release":
        # the owner's release action (admin token): on=1 writes the flag on the data disk, on=0 removes it
        flag = LOL_CENTER / "public.flag"
        if q.get("on") == "1":
            LOL_CENTER.mkdir(parents=True, exist_ok=True)
            flag.write_text(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        elif q.get("on") == "0" and flag.exists():
            flag.unlink()
        _LOL_PUB["at"] = 0.0
        return {"public": lol_public(), "flag": flag.exists(), "env": os.environ.get("LOL_PUBLIC", "0") == "1"}
    if path == "/admin/lol/rebuild":
        # admin: ask the worker to rebuild + export from the stored source records at its next loop (no data changes)
        LOL_CENTER.mkdir(parents=True, exist_ok=True)
        (LOL_CENTER / "rebuild.flag").write_text(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        return {"requested": True}
    if path == "/admin/lol.json":
        p = LOL_SUP.get("proc")
        # names only (never values) of credential-like settings, to check a bot login was entered under the expected names
        names = sorted(k for k in os.environ if any(w in k.upper() for w in ("LEAGUEPEDIA", "LIQUIPEDIA", "FANDOM", "LOL_")))
        return {"released_to_members": lol_public(), "credential_env_names_present": names,
                "worker": {"running": bool(p and p.poll() is None), "starts": LOL_SUP["starts"],
                                                         "started_at": LOL_SUP["started_at"], "last_exit": LOL_SUP["last_exit"],
                                                         "disabled": LOL_SUP["disabled"]}, "status": read("status.json")}
    if path in ("/admin/lol/coverage.json", "/admin/lol/quarantine.json", "/admin/lol/links.json", "/admin/lol/board.json",
                "/admin/lol/learning.json", "/admin/lol/slips.json", "/admin/lol/line_usual.json"):
        return read(path.rsplit("/", 1)[1]) or {"note": "not written yet"}
    if path == "/admin/lol/query.json":
        return lol_admin_query(q.get("db") or "center", q.get("sql") or "")
    # paged, read-only exports: the quote archive, the saved forecasts and settlements (the data center's database) and
    # the one LoL history (DATA_DIR/lol/history.db) - bounded pages, oldest first
    pages = {"/admin/lol/quotes.json": (LOL_CENTER / "lol.db", "market_events", "id",
                                        "id, sport, platform, market_key, event, observed_at, source_updated_at, line_id, player, team, "
                                        "opponent, match_source_id, start_time, stat_label, stat, scope, market_type, odds_type, line, "
                                        "sides, status, raw_id"),
             "/admin/lol/forecasts.json": (LOL_CENTER / "lol.db", "lol_forecasts", "id", "*"),
             "/admin/lol/settlements.json": (LOL_CENTER / "lol.db", "lol_settlements", "id", "*"),
             "/admin/lol/crosscheck.json": (LOL_CENTER / "lol.db", "crosscheck", "rowid", "rowid AS _row, *"),
             "/admin/lol/history.json": (Path(DATA_DIR) / "lol" / "history.db",
                                         "lol_games" if q.get("table") == "games" else "lol_player_games", "rowid", "rowid AS _row, *")}
    if path in pages:
        import sqlite3
        db, table, key, cols = pages[path]
        num = lambda k, d: int(q[k]) if (q.get(k) or "").isdigit() else d
        after, limit = num("after", 0), min(num("limit", 500), 5000)
        if not db.exists():
            return {"rows": [], "note": "not written yet"}
        import sqlite_ro                 # escaped read-only file URI (finding E)
        con = sqlite_ro.ro_connect(db, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            plat = q.get("platform") if table != "lol_player_games" and table != "lol_games" else None
            sql = f"SELECT {cols} FROM {table} WHERE {key} > ?" + (" AND platform = ?" if plat else "") + f" ORDER BY {key} LIMIT ?"
            rows = [dict(r) for r in con.execute(sql, (after, plat, limit) if plat else (after, limit))]
        except sqlite3.OperationalError as e:
            return {"rows": [], "note": f"not available yet ({str(e)[:80]})"}
        finally:
            con.close()
        if table == "market_events":
            for r in rows:
                r["sides"] = json.loads(r["sides"]) if r.get("sides") else None
        last = rows[-1].get("_row", rows[-1].get("id")) if rows else None
        return {"after": after, "rows": rows, "next_after": last if len(rows) == limit else None}
    return {"error": "unknown LoL view"}


_MEMPROF = {"base": None, "started": None}


def memprof(action):
    """Admin memory profiler (2026-10-18 out-of-memory hunt): action=start begins tracemalloc and takes a baseline;
    report = the 30 code lines whose retained memory grew most since the baseline + object counts by type;
    stop = ends tracing (its own overhead goes with it). Read-only for the app."""
    import gc
    import tracemalloc
    from collections import Counter
    if action == "start":
        if not tracemalloc.is_tracing():
            tracemalloc.start(8)
        _MEMPROF.update(base=tracemalloc.take_snapshot(), started=time.time())
        return {"tracing": True, "memory": _memory_report()}
    if action == "history":                       # the server's own minute samples (last 24 h) - read-only
        import membudget
        memory = _memory_report()
        memory["large_builds"] = background_turn.report()
        if "workspace_auto" in sys.modules:
            memory["ready_slips"] = sys.modules["workspace_auto"].status()
        return {"memory": memory, "history": list(membudget.HISTORY),
                "pressure_history": membudget.pressure_history()}
    if action == "jobs":                          # helper jobs: who runs, who waits since when, the last durations
        import membudget
        return {"one_at_a_time": membudget.one_job(), "jobs": membudget.jobs()}
    if action == "exceptions":
        return {"memory": _memory_report(), **_scan_exceptions()}
    if action == "map":                           # Dec 23, 2026: what holds the memory, store by store (made in the background)
        return dict(__import__("memmap").view(str(BASE)), spent=__import__("spent").STATS)
    if action == "cpu":                           # ... and what the processor time went into: threads, places in the code, routes
        return cpumap.view()
    if action == "cycles":                        # what the next full pass of the collector frees, by its makers; the last answer until then
        return __import__("short_turns").look()
    if action == "containers":
        return {"memory": _memory_report(), "containers": _scan_containers()}
    if action == "stop":
        tracemalloc.stop()
        _MEMPROF.update(base=None, started=None)
        return {"tracing": False}
    out = {"memory": _memory_report(), "tracing": tracemalloc.is_tracing()}
    if tracemalloc.is_tracing() and _MEMPROF["base"] is not None:
        snap = tracemalloc.take_snapshot()
        diff = snap.compare_to(_MEMPROF["base"], "traceback")
        out["since_s"] = round(time.time() - _MEMPROF["started"])
        out["traced_mb"] = round(tracemalloc.get_traced_memory()[0] / 1e6, 1)
        out["growth"] = [{"mb": round(d.size_diff / 1e6, 2), "count": d.count_diff,
                          "where": [f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}" for f in d.traceback][:8]}
                         for d in diff[:30]]
    gc.unfreeze()                                 # short_turns puts what is there aside once a minute; an admin's look counts it too
    out["objects"] = Counter(type(o).__name__ for o in gc.get_objects()).most_common(20)
    return out


def _scan_exceptions():
    """Live futures and exception objects that keep tracebacks (and with them every frame's locals) alive: counts, the
    raising code lines, and what holds them."""
    import asyncio
    import concurrent.futures
    import gc
    from collections import Counter
    gc.unfreeze()                                 # see memprof()
    objs = gc.get_objects()
    futs = [o for o in objs if issubclass(type(o), (concurrent.futures.Future, asyncio.Future))]      # not isinstance: it asks the object
    excs = [o for o in objs if issubclass(type(o), BaseException) and o.__traceback__ is not None]
    where, kinds = Counter(), Counter()
    for e in excs:
        tb = e.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        where[f"{tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}"] += 1
        kinds[f"{type(e).__name__}: {str(e)[:80]}"] += 1
    holders = Counter()
    for e in excs[:15]:
        for r in gc.get_referrers(e):
            if r is not objs and r is not excs:
                holders[type(r).__name__ + (f" {r.__class__.__module__}" if hasattr(r, "__class__") else "")] += 1
    fstate = Counter((type(f).__module__ + "." + type(f).__name__, getattr(f, "_state", "?"),
                      bool(getattr(f, "_exception", None))) for f in futs)
    return {"futures": [[*k, n] for k, n in fstate.most_common(10)], "exceptions_with_traceback": len(excs),
            "raised_at": where.most_common(10), "kinds": kinds.most_common(10), "held_by": holders.most_common(10)}


def _scan_containers(top=30):
    """Module-level containers of this app's own modules: entries and an estimated size (JSON length of a sample of
    items x entries x the measured Python/JSON ratio). Cheap - finds retained datasets without tracing."""
    import random
    import membudget
    base = str(BASE)
    out = []
    for mname, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", "") or ""
        if not f.startswith(base) or "site-packages" in f:
            continue
        cands = []
        for gname, v in list(vars(mod).items()):
            if gname.startswith("__"):
                continue
            cands.append((gname, v))
            d = getattr(v, "__dict__", None)              # one level into module-level objects (sources, clients, stores)
            if isinstance(d, dict) and not isinstance(v, type) and type(v).__name__ not in ("module", "function"):
                cands += [(f"{gname}.{a}", x) for a, x in list(d.items())]
            if isinstance(v, dict) and len(v) < 50:          # e.g. moneyline.SOURCES = {name: Source}
                for k2, x in list(v.items()):
                    d2 = getattr(x, "__dict__", None)
                    if isinstance(d2, dict) and not isinstance(x, type):
                        cands += [(f"{gname}[{k2}].{a}", y) for a, y in list(d2.items())]
        for gname, v in cands:
            if isinstance(v, membudget.BudgetLRU):
                st = v.stats()
                out.append({"name": f"{mname}.{gname}", "entries": st["entries"], "est_mb": st["mb"], "kind": "BudgetLRU"})
                continue
            if not isinstance(v, (dict, list, set, tuple)) or isinstance(v, type) or len(v) < 50:
                continue
            try:
                items = list(v.items()) if isinstance(v, dict) else list(v)
                sample = random.sample(items, min(40, len(items)))
                per = sum(membudget.json_cost(x) for x in sample) / max(len(sample), 1)
                out.append({"name": f"{mname}.{gname}", "entries": len(v), "est_mb": round(per * len(v) / 1e6, 1),
                            "kind": type(v).__name__})
            except Exception as e:
                out.append({"name": f"{mname}.{gname}", "entries": len(v), "error": type(e).__name__})
    return sorted(out, key=lambda r: -(r.get("est_mb") or 0))[:top]


def _memory_report():
    """The whole container as Render counts it (cgroup), this web process, the LoL worker, and the bounded caches."""
    import membudget
    out = membudget.process_memory()
    proc = LOL_SUP.get("proc")
    if proc is not None and proc.poll() is None:
        out["lol_worker_rss_mb"] = membudget.rss_of(proc.pid)
    out["allocator"] = dict(membudget.ALLOC)
    out["processes_mb"] = membudget.processes()
    out["sampled_peaks"] = dict(membudget.PEAK)            # highest minute samples since this process started
    out["history_minutes"] = len(membudget.HISTORY)       # /admin/memprof.json?action=history
    learning_module = sys.modules.get("learning")
    out["learning_memory_admission"] = dict(getattr(learning_module, "STATE", {}).get("memory_admission") or {})
    out["jobs"] = membudget.jobs()
    out["large_builds"] = dict(background_turn.COUNTS, cap=background_turn.MAX_LEADERS,
                               enabled=background_turn.pressure_on())
    out["caches"] = {"bo3_finished": bo3._MEM.stats(), "bo3_expiring": bo3._TMEM.stats(), "contexts": cs2_scout._CONTEXT.stats(),
                     "hltv_source": (sys.modules["hltv_source"]._MEM.stats() if "hltv_source" in sys.modules else None),
                     "results": {"entries": len(_RESULTS), "mb": round(_RES_BYTES[0] / 1e6, 1),
                                 "budget_mb": round(RESULTS_MAX_BYTES / 1e6)}}
    return out


def lol_admin_query(which, sql):
    """Admin audit view: one read-only SELECT on the LoL data center (center) or history database. Opened read-only, and
    an authorizer allows only reads (no ATTACH, PRAGMA writes or any change); 5000 rows, 15 s."""
    import sqlite3
    db = {"center": LOL_CENTER / "lol.db", "history": Path(DATA_DIR) / "lol" / "history.db"}.get(which)
    if db is None or not db.exists():
        return {"error": "unknown or missing database"}
    if not sql.lstrip().lower().startswith(("select", "with")):
        return {"error": "SELECT only"}
    ok = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
    import sqlite_ro                 # escaped read-only file URI (finding E)
    con = sqlite_ro.ro_connect(db, timeout=10)
    con.row_factory = sqlite3.Row
    con.set_authorizer(lambda action, *a: sqlite3.SQLITE_OK if action in ok else sqlite3.SQLITE_DENY)
    t0 = time.time()
    con.set_progress_handler(lambda: 1 if time.time() - t0 > 15 else 0, 20000)
    try:
        cur = con.execute(sql)
        rows = [dict(r) for r in cur.fetchmany(5000)]
        return {"rows": rows, "truncated": len(rows) == 5000, "seconds": round(time.time() - t0, 2)}
    except sqlite3.Error as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    finally:
        con.close()


def start_research():
    """Boot (its own thread, after the grading threads): load matchid's tables, then start the moneyline refreshers.
    Each step in its own try - a failure here never touches grading, /health or the other step."""
    try:
        import matchid
        RESEARCH["matchid_ready"] = matchid.warm()
    except Exception as e:
        RESEARCH["errors"].append(f"matchid: {type(e).__name__}: {str(e)[:160]}")
    try:                                   # map veto (veto_serve, veto-1): DISPLAY + LOGGING only - its own background thread
        import veto_serve                  # builds the table in a child process, predicts board matches once per input
        veto_serve.BUSY = members_busy     # change; members only read the stored answer; it steps aside for a crowd
        veto_serve.run_build = veto_build_in_turn(veto_serve.run_build)
        RESEARCH["veto_started"] = veto_serve.start()
    except Exception as e:
        RESEARCH["errors"].append(f"veto: {type(e).__name__}: {str(e)[:160]}")
    try:                                   # Thunderpick partner odds: one poller, shared request budget (admin-only until
        import thunderpick                 # adaptive poller, matching, evidence-gated Thunderpick-first policy
        import market_odds
        thunderpick.ON_ACTIVATE = lambda: market_odds.compare(_tp_compare_rows())
        RESEARCH["thunderpick_started"] = thunderpick.start()
    except Exception as e:
        RESEARCH["errors"].append(f"thunderpick: {type(e).__name__}: {str(e)[:160]}")
    if os.environ.get("MONEYLINES", "1") != "1":       # MONEYLINES=0: refreshers off (the tab then shows "unavailable")
        return
    try:
        import moneyline
        RESEARCH["moneyline_started"] = moneyline.start()
        try:                                   # 0U side + HLTV reasoning per moneyline (ml_sides): one bulk read per minute
            import ml_sides
            ml_sides.start(moneyline.board)
            RESEARCH["sides_started"] = True
        except Exception as e:
            RESEARCH.setdefault("errors", []).append(f"ml_sides: {type(e).__name__}: {str(e)[:120]}")
    except Exception as e:
        RESEARCH["errors"].append(f"moneyline: {type(e).__name__}: {str(e)[:160]}")


_MODEL_STATE = {}


def validated_features(d):
    """Features that passed BOTH stages: promoted on development / validation (freeze.promoted) AND a frozen test-set
    result whose gain-vs-market CI lower bound is above zero. A validation-only promotion (no --final run yet, or a test
    CI touching zero) is not 'validated'."""
    st = (d or {}).get("staged") or {}
    test = st.get("test") or {}
    out = []
    for k in ((st.get("freeze") or {}).get("promoted") or []):
        ci = (test.get(k) or {}).get("gain_vs_market_ci") if isinstance(test.get(k), dict) else None
        if ci and ci[0] is not None and ci[0] > 0:
            out.append(k)
    return out


def ml_model_state():
    """Is there a walk-forward validated moneyline feature? Read from ml_eval_results.json once. No live model
    exists yet, so members get the market baseline and no model probability either way."""
    if not _MODEL_STATE:
        validated, val_promoted, at = [], [], None
        try:
            with open(BASE / "ml_eval_results.json", encoding="utf-8") as f:
                d = json.load(f)
            val_promoted = list((((d.get("staged") or {}).get("freeze") or {}).get("promoted")) or [])
            validated = validated_features(d)
            at = d.get("generated_at")
        except Exception:
            pass
        _MODEL_STATE.update(promoted=validated, val_promoted=val_promoted, evaluated_at=at, available=False,
                            probability=None,
                            label=MODEL_NOT_VALIDATED if not validated else
                            "Model: validated features exist but no live model is deployed - market baseline shown, no recommendation")
    return dict(_MODEL_STATE)


def ml_sides_for(board, tp_blocks=None):
    """The picked side per board match (memory only - the side picker refreshes in the background). tp_blocks:
    Thunderpick's block per match (moneyline.tp_block) -> the side's Thunderpick-first input (ml_sides "ml-sides-2")."""
    import ml_sides
    import moneyline
    if tp_blocks is None:
        return ml_sides.sides_for_board(board, detail=False)
    return ml_sides.sides_for_board(board, detail=False, tp_blocks=tp_blocks, tp_policy=moneyline.tp_policy())


# what the Moneylines tab says about Thunderpick's rule (members; the exchanges' own frozen rule is moneyline.BASELINE_RULE)
TP_RULE = ("Thunderpick (primary bookmaker source): a price is used only when the match is in Thunderpick's latest "
           "successful answer, that answer is at most {age} s old (75 min since 2026-10-16; our retrieval time - the feed publishes no quote "
           "time), the market is the event-level 'Match Winner' (read as the series winner from its label - two "
           "outcomes, no draw price; not provider-confirmed), the format is best-of-1, 3 or 5, and the match has not "
           "started (the feed has no live flag). Decimal odds d -> raw implied chance 1/d (the two add up to more than "
           "100% by the bookmaker margin) -> market-implied probability = each raw implied chance divided by their sum "
           "(proportional margin removal). Listed odds only: the feed gives no stake limits or execution confirmation.")
_TP_STATE_KEYS = ("source", "state", "label", "quotes_confirmed_at", "last_success_at", "last_nonempty_at", "time_basis",
                  "policy_active")


def member_source_note(note):
    """A Polymarket / Kalshi status note for members: no exception text, upstream messages or URLs - just what it means
    (2026-10-13 audit: members saw 'HTTPError: 429 Client Error: Too Many Requests for url: https://api...')."""
    if not note:
        return note
    s = str(note)

    def words(err):
        e = str(err or "")
        code = re.search(r"\b([45]\d\d)\b", e)
        if (code and code.group(1) == "429") or "Too Many Requests" in e:
            return "rate-limited by the provider"
        if code and code.group(1).startswith("5"):
            return "the provider returned an error"
        if re.search(r"timed? ?out|Timeout", e, re.I):
            return "the request timed out"
        if re.search(r"Connection|resolve|unreachable", e, re.I):
            return "connection problem"
        return f"HTTP {code.group(1)}" if code else "refresh failed"
    m = re.match(r"^(stale: \S+ refresh failing \()(.*)(\); last good data \d+s old)$", s, re.S)
    if m:
        return m.group(1) + words(m.group(2)) + m.group(3)
    m = re.match(r"^(\S+ has not loaded yet \()(.*)(\))$", s, re.S)
    if m:
        return m.group(1) + words(m.group(2)) + m.group(3)
    if re.search(r"https?://|Error|Exception|Traceback", s):
        return words(s)
    return s[:200]


_RAW_RE = re.compile(r"https?://|Traceback|host=|port=|\b\w+(Error|Exception)\b")


def _member_reason(s):
    """A moneyline block / baseline reason for members (2026-10-13 audit): a source note inside it ('stale: kalshi refresh
    failing (<raw error>); last good data 40s old') gets member_source_note's words; any other raw error text the same."""
    if not s or not _RAW_RE.search(str(s)):
        return s
    s = re.sub(r"stale: \S+ refresh failing \(.*?\); last good data \d+s old", lambda m: member_source_note(m.group(0)), str(s))
    return member_source_note(s) if _RAW_RE.search(s) else s


def _member_text(s, n=160):
    """Free text from a provider / reader shown to members: no URLs; anything that reads like an exception or a connection
    string becomes member_source_note's words."""
    s = re.sub(r"https?://\S+", "", str(s or "")).strip()
    if not s:
        return None
    return member_source_note(s) if _RAW_RE.search(s) else s[:n]


def moneylines_payload():
    """The member view of moneyline.board(): slimmed (no raw platform payloads / rules text), team A first.
    Thunderpick first (2026-10-13): one block per linked match (moneyline.tp_block - memory only), the SAME blocks feed
    the 0U side (ml-sides-2), the card, the usable-price filter and its count."""
    import moneyline
    st = moneyline.status()
    board = moneyline.board()
    tp_blocks = [moneyline.tp_block(e) if e.get("match_id") else None for e in board]
    extras = _tp_only_matches({e.get("match_id") for e in board if e.get("match_id")})
    extra_inputs = [dict(m, teams={k: {"name": m["teams"][k]} for k in ("a", "b")}) for m in extras]
    try:
        sides = ml_sides_for(board + extra_inputs, tp_blocks + [m["thunderpick"] for m in extras])
    except Exception:
        sides = [None] * (len(board) + len(extras))
    tp_by_mid = {e["match_id"]: b for e, b in zip(board, tp_blocks) if e.get("match_id")}
    out = []
    for e, side in zip(board, sides):
        pl = {}
        for p, b in (e.get("platforms") or {}).items():
            if not b:
                pl[p] = None
                continue
            blk = {k: b.get(k) for k in _ML_BLOCK_KEYS}
            blk["url"] = b.get("url") if p == "polymarket" else None      # Kalshi's page URL form is unverified - not linked
            blk["reason"] = _member_reason(blk.get("reason"))
            pl[p] = blk
        base = dict(e.get("baseline") or {})
        base["reason"] = _member_reason(base.get("reason"))
        out.append({"match_id": e.get("match_id"), "link_status": e.get("link_status"), "link_reason": e.get("link_reason"),
                    "teams": {"a": (e.get("teams") or {}).get("a", {}).get("name"), "b": (e.get("teams") or {}).get("b", {}).get("name"),
                              "names_by_platform": dict((e.get("teams") or {}).get("names_by_platform") or {})},
                    "event": e.get("event"), "start": e.get("start"), "started": bool(e.get("started")),
                    "tie_possible": bool(e.get("tie_possible")), "bo": e.get("bo"), "scope": "series",
                    "platforms": pl,
                    "baseline": {k: base.get(k) for k in ("prob_a", "platform", "label", "reason", "model_version")},
                    "disagreement": bool(e.get("disagreement")), "disagreement_gap": e.get("disagreement_gap"),
                    "side": side})
    out = _merge_unlinked(out)
    for m in out:                           # Thunderpick first (2026-10-13): its block per linked match, team A view
        tb = tp_by_mid.get(m["match_id"]) if m.get("match_id") else None
        # a reader error is not "no event" (2026-10-13 review): the card says it could not be read; the side already fell
        # back with that same reason (the block is never eligible) and the forecast log skips that pass
        err = bool(tb and tb.get("availability") == moneyline.TP_READ_ERROR)
        m["thunderpick"] = None if err else tb
        # members can tell "no Thunderpick event" from "not looked up" (an unlinked card is never matched to Thunderpick)
        m["thunderpick_note"] = (None if m["thunderpick"] else
                                 f"Thunderpick: {moneyline.TP_STATE_LABEL[moneyline.TP_READ_ERROR].lower()}" if err else
                                 "Thunderpick: no event linked to this match" if m.get("match_id") else
                                 "Thunderpick: not checked - this card is not tied to one HLTV match")
    import workspace_game_books
    norm = _norm_team()
    for i, match in enumerate(extras, len(board)):
        if i < len(sides):
            match["side"] = sides[i]
    out.extend(extras)
    for m in out:
        if not m["started"]:
            workspace_game_books.attach_series_pick(m, lambda block, a, b: _oriented_prob(block, a, b, norm))
    tps = _thunderpick_state()
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "matches": out,
            "sources": {k: {x: (member_source_note(v.get(x)) if x == "note" else v.get(x))
                            for x in ("ok", "stale", "age_s", "last_success", "note", "listings")} for k, v in st.items()},
            "rule": moneyline.BASELINE_RULE, "model_version": moneyline.MODEL_VERSION,
            "thunderpick_rule": TP_RULE.format(age=tps.get("max_age_s") or 180),
            "model": {k: v for k, v in ml_model_state().items() if k != "val_promoted"},
            "recommendation": SHADOW_LABEL, "scope": "series", "thunderpick": tps}


def _tp_only_matches(seen_ids, now=None):
    """Matches Thunderpick lists that no exchange lists (2026-10-13 owner: Thunderpick is the primary bookmaker source on
    Moneylines): one card per CORRECTLY MATCHED Thunderpick event (canonical HLTV id, never ambiguous) that is not already
    on the board - team A = the canonical team A, its block from the same reader as every other card. No exchange
    platforms, no baseline and no 0U side (the side rules are defined on exchange prices); started matches left out."""
    try:
        import thunderpick, moneyline
        with thunderpick.POLLER.lock:
            recs = dict(thunderpick.POLLER.matched)
    except Exception:
        return []
    out = []
    for mid, rec in recs.items():
        if not mid or mid in seen_ids or not str(mid).startswith("hltv:") or rec.get("ambiguous"):
            continue
        e = rec.get("event") or {}
        start = rec.get("hltv_start") or rec.get("start_utc")
        bo = rec.get("hltv_bo")
        blk = moneyline.tp_block({"match_id": mid, "start": start, "bo": bo}, now)
        if not blk or blk.get("availability") in (moneyline.TP_READ_ERROR, "started") or blk.get("started"):
            continue
        a, b = (e.get("team2"), e.get("team1")) if rec.get("flipped") else (e.get("team1"), e.get("team2"))
        out.append({"match_id": mid, "link_status": "linked", "link_reason": "Thunderpick event matched to the HLTV match",
                    "teams": {"a": a, "b": b, "names_by_platform": {"thunderpick": {"a": a, "b": b}}},
                    "event": e.get("tournament") or e.get("competition"), "start": start, "started": False,
                    "tie_possible": bo == 2, "bo": bo, "scope": "series", "platforms": {"polymarket": None, "kalshi": None},
                    "baseline": {"prob_a": None, "platform": None, "label": None,
                                 "reason": "no exchange lists this match - Thunderpick only", "model_version": None},
                    "disagreement": False, "disagreement_gap": None, "side": None, "thunderpick_only": True,
                    "thunderpick": blk, "thunderpick_note": None})
    return out


def _tp_compare_rows(last=400):
    """Recent forecasts with their saved grader inputs + the pick's team / opponent / start (for market_odds.compare)."""
    fc = picklog.export_forecasts(inputs=True, last=last)
    picks = {p["id"]: p for p in picklog.export()}
    rows = []
    for f in fc:
        p = picks.get(f.get("pick_id"))
        if not p or not f.get("inputs"):
            continue
        rows.append({"forecast_id": f["id"], "inputs": f["inputs"], "team": p.get("team"), "opponent": p.get("opponent"),
                     "start": p.get("match_start"), "player": p.get("player")})
    return rows


def _tp_unmatched():
    """Admin coverage view: (1) current Thunderpick events that link to no canonical match, with the reason; (2) the
    open board matches whose projections fall back from Thunderpick, with the reason. Read-only, no upstream call."""
    import thunderpick as T
    p = T.POLLER
    tz = T.tz_state(p.db)
    off = tz.get("offset_h") if tz.get("resolved") else None
    with p.lock:
        matched = set(p.matched)
    evs, events_out = p.events(), []
    for e in evs:
        row = {"teams": [e.get("team1"), e.get("team2")], "start": e.get("start_raw"), "tournament": e.get("tournament"),
               "source_event_id": e.get("source_event_id")}
        if e.get("problem"):
            events_out.append(dict(row, why=f"invalid event: {e['problem']}"))
            continue
        m = T.match_event(e, off, p.canonical_fn)
        if m.get("match_id") in matched:
            continue
        events_out.append(dict(row, match_id=m.get("match_id"),
                               why=m.get("reason") or "ambiguous: two Thunderpick events link to this match"))
    # the board side comes from what the grader actually used (each open pick's latest saved provenance), not from the
    # pick's team label: picks.team was written from the player's BO3.gg PROFILE team (pb.current_team), which can differ
    # from the team he plays for in this match. ALLE (2026-10-13): BO3.gg profile 'UNO MILLE' (a separate HLTV team,
    # 11555 - his former team), while PrizePicks / Underdog list him under 'ex-Keyd Stars' and the grader graded him for
    # ex-Keyd Stars vs Galorys (playing_for) - so the label said 'UNO MILLE' for a match priced as ex-Keyd Stars.
    latest = {}
    for f in picklog.export_forecasts(inputs=True, last=4000):          # newest first
        latest.setdefault(f.get("pick_id"), f)
    by = {}
    for k in picklog.export():
        if k.get("status") != "open" or not k.get("team"):
            continue
        pv = ((latest.get(k["id"]) or {}).get("inputs") or {}).get("odds_provenance") or {}
        m = by.setdefault((k["team"], k.get("opponent"), k.get("match_start")), {"sources": {}, "why": {}})
        src = pv.get("selected") or ("no market" if pv else "no saved provenance")
        m["sources"][src] = m["sources"].get(src, 0) + 1
        if pv.get("fallback_reason"):
            m["why"][pv["fallback_reason"]] = m["why"].get(pv["fallback_reason"], 0) + 1
    board = [{"team": t, "opponent": o, "start": s, "latest_sources": v["sources"], "fallback_reasons": v["why"]}
             for (t, o, s), v in by.items() if "thunderpick" not in v["sources"]]
    return {"events": len(evs), "matched": len(matched), "unmatched_events": events_out,
            "open_matches": len(by), "open_matches_without_thunderpick": board,
            "basis": "board side = each open pick's latest saved forecast provenance (what the grader used)"}


_TP_ENDPOINT_KEYS = ("last_request_at", "last_request_outcome", "last_success_at", "last_nonempty_at", "latest_answer_empty",
                     "serving_snapshot_at", "held_through_empty_at", "restored_after_restart", "next_attempt", "current")


def tp_admin_view(samples=3):
    """Admin, read-only (never an upstream request): thunderpick.admin_view (status, request audit, policy, inventories)
    + a per-endpoint summary of the freshness fields (last request / outcome / success / nonempty answer / serving
    snapshot), the market-type registry (thunderpick.market_types) and exactly what members are told."""
    import thunderpick as T
    v = dict(T.admin_view(samples) or {})
    eps = ((v.get("status") or {}).get("endpoints") or {})
    v["endpoint_summary"] = {n: {k: e.get(k) for k in _TP_ENDPOINT_KEYS if k in e} for n, e in eps.items() if isinstance(e, dict)}
    if "market_types" not in v and hasattr(T, "market_types"):
        try:
            v["market_types"] = T.market_types()
        except Exception as e:      # noqa: BLE001 - the view still answers
            v["market_types"] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    v["member_public_state"] = _thunderpick_state()
    v["probe_route"] = "/admin/thunderpick_probe?path=cs2|csgo - one request through the gateway (this view never sends one)"
    return v


def tp_probe(name):
    """The explicit admin probe: thunderpick.probe(name) (gateway budget, cooldown and in-flight lease shared with the
    poller); an older thunderpick.py without probe() -> the same single gateway request through admin_view's probe."""
    import thunderpick as T
    fn = getattr(T, "probe", None)
    out = fn(name) if fn is not None else (T.admin_view(0, probe=name) or {}).get("probe")
    return {"path": name, "result": out, "public_state": _thunderpick_state()}


def _tp_redact(obj):
    """Belt and braces for the Thunderpick admin views: the API key never leaves the server, whatever a view returns."""
    s = json.dumps(obj, default=str)
    try:
        import thunderpick
        k = thunderpick._key()
    except Exception:
        k = None
    if k and len(k) >= 6 and k in s:
        s = s.replace(k, "[redacted]")
    return s.encode()


def _thunderpick_state():
    """Thunderpick's honest state for the Moneylines tab (rate-limited / unavailable / setting up / empty / current) -
    its prices are not shown until the CS2 market is confirmed, and Polymarket / Kalshi are never relabelled as it.
    Only the member keys: quotes_confirmed_at = the retrieval time of the snapshot serving current quotes (never a max
    over an endpoint that answered empty - that overstated freshness), plus max_age_s (the quote limit)."""
    try:
        import thunderpick
        ps = thunderpick.public_state() or {}
        out = {k: ps.get(k) for k in _TP_STATE_KEYS if k in ps}
        out.setdefault("source", "thunderpick")
        out["max_age_s"] = getattr(thunderpick, "QUOTE_MAX_AGE_S", 180)
        if ps.get("state") == "ok" and ps.get("policy_active") is False:   # feed fine, prices not used yet - say so
            out["label"] = "Thunderpick odds retrieved - not used yet (its market's meaning is still being tested on BO3 prices)"
        return out
    except Exception as e:
        return {"source": "thunderpick", "state": "unavailable", "label": f"Thunderpick unavailable ({type(e).__name__})"}


def _norm_team():
    try:
        from matchid import norm
        return norm
    except Exception:
        return lambda x: re.sub(r"[^a-z0-9]+", "", str(x or "").lower())


def _oriented_prob(blk, name_a, name_b, norm):
    """A block's probability for the card's team A, read by the block's OWN team_a_name (an unlinked match may list
    the teams the other way round on the other exchange). None when the block's team can't be placed exactly."""
    if not blk or blk.get("prob_a") is None:
        return None
    own = norm(blk.get("team_a_name"))
    if own and own == norm(name_a):
        return blk["prob_a"]
    if own and own == norm(name_b):
        return round(1 - blk["prob_a"], 4)
    return None


def _merge_unlinked(rows):
    """Display only: an unlinked match listed on BOTH exchanges arrives as two one-platform entries (moneyline.py never
    joins what it can't link). Show it once when the two entries name exactly the same two teams (normalised: case,
    accents, punctuation - never fuzzy) and start within 3 h. It stays unlinked: no match id, never a baseline. Each
    platform block keeps its own team_a_name, so a reversed team order is still read correctly.
    The merged card (merged_unlinked) compares the two prices only after orienting both to the card's team A by each
    block's own team_a_name, and only when both quotes are usable; otherwise disagreement_gap stays None (the page then
    says the prices were not compared - never 'agree')."""
    norm = _norm_team()
    keyed, out = {}, []
    for m in rows:
        plats = [p for p, b in m["platforms"].items() if b]
        if m["match_id"] or len(plats) != 1:
            out.append(m)
            continue
        names = frozenset((norm(m["teams"]["a"]), norm(m["teams"]["b"])))
        st = comparison._ts(m.get("start"))
        twin = next((x for x in keyed.get(names, []) if not x["platforms"].get(plats[0]) and st and comparison._ts(x.get("start"))
                     and abs((comparison._ts(x["start"]) - st).total_seconds()) <= 3 * 3600), None)
        if twin is None or len(names) != 2:
            keyed.setdefault(names, []).append(m)
            out.append(m)
            continue
        twin["platforms"][plats[0]] = m["platforms"][plats[0]]
        twin["teams"]["names_by_platform"].update(m["teams"]["names_by_platform"])
        # the agreement fields were computed when the twin had ONE platform: never carry them over
        twin.update(merged_unlinked=True, disagreement=False, disagreement_gap=None)
        blks = [b for b in twin["platforms"].values() if b]
        if len(blks) == 2 and all(b.get("usable") for b in blks):
            ps = [_oriented_prob(b, twin["teams"]["a"], twin["teams"]["b"], norm) for b in blks]
            if None not in ps:
                gap = round(abs(ps[0] - ps[1]), 4)
                twin.update(disagreement_gap=gap, disagreement=gap >= moneyline_disagree() - 1e-9)
    return out


def moneyline_disagree():
    try:
        import moneyline
        return moneyline.DISAGREE
    except Exception:
        return 0.05


_GB = {}                                                      # book -> (built_at, board_payload)
_GB_LOCKS = {"underdog": threading.Lock(), "prizepicks": threading.Lock()}


_GB_READY = {}  # per-book marker for visibility and staking constraints


def _cs2_board_gate(g):
    """Only constraints on a visible grade. Retry times/counts and ordinary regrade clocks stay hot."""
    if not g.get("side"):
        return None
    return (g["side"], g.get("graded_line"), g.get("graded_sides"), g.get("match_start"),
            g.get("state"), g.get("available") is False, bool(g.get("hltv_retry")),
            g.get("units"), g.get("ua_cap"))


def _publish_cs2_grade(r, graded):
    """Expire this book's payload on admission, removal, or a change to the active constraints."""
    prior = BOARD.get(r["id"]) or {}
    BOARD[r["id"]] = graded
    if _cs2_board_gate(prior) != _cs2_board_gate(graded):
        _GB_READY[r.get("book") or "underdog"] = object()


def _beside():
    """std-1: both apps' rows, only to name a prop's standard line; none on a failed read (each app's own rows then decide)."""
    try:
        return _bs_rows()
    except Exception:
        traceback.print_exc()
        return []


def graded_board(book, max_age=5.0):
    """One builder per book. Readers share the payload until max_age or a change of constraints."""
    # Containment affects the allocation under the eligible-only exposure rule.
    units = letter_containment.key("cs2") if _eligible_cap_enabled() else units_all.enabled()
    ua = units, _GB_READY.get(book)
    hit = _GB.get(book)
    if hit and time.time() - hit[0] <= max_age and hit[2:3] == (ua,):
        return hit[1]
    with _GB_LOCKS[book]:
        ua = units, _GB_READY.get(book)
        hit = _GB.get(book)
        if not hit or time.time() - hit[0] > max_age or hit[2:3] != (ua,):
            hit = _GB[book] = (time.time(), board_payload(book), ua)
            _closing_observe(book, hit[1])
    return hit[1]


def studio_board(book, max_age=5.0):
    """graded_board as members read its letters (letter_containment.cs2_board), made once per copy and kept beside it."""
    doc = graded_board(book, max_age)
    hit = _GB.get(book)
    if hit and hit[1] is doc and len(hit) > 3:
        return hit[3]
    with _GB_LOCKS[book]:
        hit = _GB.get(book)
        if not (hit and hit[1] is doc):
            return letter_containment.cs2_board(doc, _beside)
        if len(hit) < 4:
            hit = _GB[book] = hit[:3] + (letter_containment.cs2_board(doc, _beside),)
        return hit[3]


def line_usual_rows(now=None):
    """lu-1 (cs2_line_usual.start): each book's shared graded-board copy that is at most BOARD_TTL old (a book with an older copy
    is left out: the pass keeps its last answer for it), or None when no copy is fresh (the pass waits). Never builds a board
    (no graded_board call, no _GB_LOCKS)."""
    now = time.time() if now is None else now
    out, seen = {}, {}
    for bk_ in ("underdog", "prizepicks"):
        hit = _GB.get(bk_)
        if hit is not None and now - hit[0] <= BOARD_TTL:
            out[bk_] = list((hit[1] or {}).get("rows") or ())
            seen[bk_] = hit[0]
    LINE_USUAL_SEEN.clear()
    LINE_USUAL_SEEN.update(seen)                  # the build time of each copy returned: the offers' observed time (lu-1 side rows)
    return out or None


LINE_USUAL_SEEN = {}


_CL_MOVED = {}                                                # book -> graded rows whose feed line moved (latest board build)
_CL_ID_KEYS = ("nick", "team_name", "opp_name", "match_slug", "settle_slug", "match_start")


def _closing_moved(moved, r, g, book):
    """SCOUT_CLOSING_LINES only: a graded row hidden while its moved line is regraded still reports the platform's CURRENT
    line to the closing-line store (a late move is never saved as the old line). Never shown, never graded."""
    if moved is None:
        return
    try:
        from slip_builder import lock_iso
        x = dict(r, **{k: g.get(k) for k in _CL_ID_KEYS})
        x["book"] = x.get("book") or book
        x["scope"] = r.get("scope") or "12"
        x["match_id"] = _row_match_id(x)
        x["lock_at"] = lock_iso(x)
        moved.append(x)
    except Exception:
        pass


def _closing_observe(book, payload):
    """SCOUT_CLOSING_LINES (owner flag, default off): each fresh board copy's pre-lock lines; the last one before lock is saved
    once (closing_lines.py, append-only). Display / diagnostics data only, never a grade input; never breaks the board."""
    if os.environ.get("SCOUT_CLOSING_LINES") != "1":
        return
    try:
        import closing_lines
        closing_lines.observe(book, list((payload or {}).get("rows") or []) + list(_CL_MOVED.get(book) or []))
    except Exception:
        pass


_SETTLED = [0.0, None]


def studio_track_record():
    """The studio's honest note, each count under its OWN builder tag (cached 5 min):
    studio_settled = settled batches of the studio builder (slip_builder.VERSION) - 0 until a studio settler exists
    (slip_batches only ever settles its own shadow builder); shadow_settled = slip_batches' shadow builder
    (slip_batches.VERSION, a different algorithm) - never presented as the studio's record."""
    if _SETTLED[1] is None or time.time() - _SETTLED[0] > 300:
        import slip_builder
        rec = {"builder": slip_builder.VERSION, "studio_settled": 0,
               "shadow_builder": getattr(slip_batches, "VERSION", None), "shadow_settled": 0}
        try:
            res = slip_batches.results()
            rec["shadow_settled"] = len(res)
            rec["studio_settled"] = sum(1 for r in res if isinstance(r, dict) and r.get("version") == slip_builder.VERSION)
        except Exception:
            pass
        _SETTLED[:] = [time.time(), rec]
    return dict(_SETTLED[1])


def settled_batches():
    """Settled batches of the STUDIO builder (studio-1) only - see studio_track_record."""
    return studio_track_record()["studio_settled"]


_STUDIO_HITS, _STUDIO_EV_HITS, _STUDIO_GUARD = {}, {}, threading.Lock()
_APPLE_PURCHASE_HITS, _APPLE_NOTICE_HITS, _APPLE_CHECK_HITS = {}, {}, {}
_LOGIN_HITS, _CALLBACK_HITS = {}, {}                 # separate from member activity and each other
_SLIP_LOG_HITS = {}                                   # /api/slip_log: its own per-member bucket (studio_rate_ok)
_MC_HITS = {}                                         # /api/match_compare: its own per-member bucket (audit 20)
_SEARCH_BO3_HITS = {}                                 # /api/search BO3.gg fallback: its own per-member bucket (audit 2026-10-26)


def match_compare_problem(q):
    """Why a /api/match_compare query is refused, or None (audit 20: every value is part of the cache key and of the
    projection keys, so a member looping start dates or names made fresh HLTV queries and cache entries each time)."""
    if (q.get("maps") or "12") not in ("1", "12", "123"):
        return "bad maps"
    if any(len(q.get(k) or "") > MC_TEAM_MAX for k in ("team", "opponent", "team_slug", "opp_slug")):
        return "name too long"
    st = comparison._ts(q.get("start"))
    if st is None:
        return None                                   # no usable start: projected as today (cs2_scout.match_day)
    if st.tzinfo is None:
        st = st.replace(tzinfo=timezone.utc)
    if st > datetime.now(timezone.utc) + timedelta(days=MC_START_AHEAD_D):   # each future day = new projection keys
        return "start out of range"
    return None


def studio_rate_ok(member, idem=None, bucket=None, limit=None):
    """Per-member sliding 60 s window. A request repeating an idem key already counted in the window is free (a retry of
    the same press - studioCall re-sends 502/503/504 and the 409/404 path re-sends once); a new key is counted only when
    it passes. bucket / limit: the verify + event bucket (_STUDIO_EV_HITS, STUDIO_EVENTS_PER_MIN) is separate."""
    d = _STUDIO_HITS if bucket is None else bucket
    limit = STUDIO_BUILDS_PER_MIN if limit is None else limit
    now = time.time()
    with _STUDIO_GUARD:
        if len(d) > 50000:
            d.clear()
        hits = [(t, k) for t, k in d.get(member, []) if now - t < 60]
        if idem is not None and any(k == idem for _, k in hits):
            d[member] = hits
            return True
        ok = len(hits) < limit
        if ok:
            hits.append((now, idem))
        d[member] = hits
        return ok


def _no_json_constant(c):
    raise ValueError(f"{c} is not allowed")


_IDEM_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")
_BATCH_RE = re.compile(r"^[0-9a-f]{12}-\d{1,9}$")
_SLIP_RE = re.compile(r"^[0-9a-f]{12}-\d{1,9}/b\d{1,9}/s\d{1,4}$")
_SETTING_KEYS = {"book", "side", "stat", "scope", "market", "sizes", "count", "counts", "overlap", "max_uses", "fill",
                 "must_include"}
_ROW_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")    # a board row id (Underdog line uuid, "pp:<line id>")


def studio_settings(s):
    """Member settings -> slip_builder settings, bounded. ValueError (-> 400) on anything outside the studio's choices."""
    if not isinstance(s, dict) or set(s) - _SETTING_KEYS:
        raise ValueError("settings must be an object with: " + ", ".join(sorted(_SETTING_KEYS)))
    for k in ("book", "side", "stat", "scope", "market", "overlap", "fill"):
        if k in s and not isinstance(s[k], str):
            raise ValueError(f"{k} must be text")
    if str(s.get("market") or "standard").lower() == "moneyline":
        raise ValueError("moneylines are not built into slips (shadow only)")
    sizes = s.get("sizes", [2, 3, 4])
    if not isinstance(sizes, list) or not 1 <= len(sizes) <= 3:
        raise ValueError("sizes must be a list of 2, 3 and/or 4")
    if not all(isinstance(n, int) and not isinstance(n, bool) and n in (2, 3, 4) for n in sizes):
        raise ValueError("sizes must be a list of 2, 3 and/or 4")          # floats, Infinity, NaN, bools: 400, never 500
    for k in ("count",):
        if k in s and not (isinstance(s[k], int) and not isinstance(s[k], bool) and 1 <= s[k] <= 10):
            raise ValueError("count must be 1-10")
    if "counts" in s:
        c = s["counts"]
        if not isinstance(c, dict) or len(c) > 3 or not all(str(k) in ("2", "3", "4") and isinstance(v, int)
                                                            and not isinstance(v, bool) and 1 <= v <= 10 for k, v in c.items()):
            raise ValueError("counts must map 2/3/4 to 1-10")
    if "max_uses" in s:
        m = s["max_uses"]
        if not isinstance(m, dict) or set(m) - {"player", "match"} or not all(
                isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 3 for v in m.values()):
            raise ValueError("max_uses must be {player, match} with values 1-3")
    if "must_include" in s:                              # "build around": up to 2 board row ids (U7 shared contract)
        m = s["must_include"]
        if not isinstance(m, list) or len(m) > 2 or not all(isinstance(x, str) and _ROW_ID_RE.match(x) for x in m):
            raise ValueError("must_include must be a list of up to 2 board row ids")
    import slip_builder
    return slip_builder.normalize_settings(s)


_SNAPC = {"at": 0.0, "data": None}


def _snapshot_counts():
    """ml_snapshots.db counts (read-only connection, cached 10 min). Never a full scan of ml_quotes: the total is its
    largest rowid (rows are never deleted, so it equals COUNT(*)), per-platform figures cover the last 24 h through the
    received_ts index; ml_forecasts is small (one row per match per change / 30 min)."""
    if _SNAPC["data"] is not None and time.time() - _SNAPC["at"] < 600:
        return _SNAPC["data"]
    import sqlite3
    import moneyline
    p = moneyline.db_path()
    if not p.exists():
        out = {"exists": False}
    else:
        import sqlite_ro                 # escaped read-only file URI (finding E)
        con = sqlite_ro.ro_connect(p, timeout=5)
        try:
            since = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S")
            total = con.execute("SELECT MAX(rowid) FROM ml_quotes").fetchone()[0] or 0
            quotes = {pl: {"rows_24h": n, "usable_24h": int(u or 0), "linked_matches_24h": m, "last_received": last}
                      for pl, n, u, m, last in con.execute(
                          "SELECT platform, COUNT(*), SUM(usable), COUNT(DISTINCT match_id), MAX(received_ts) FROM ml_quotes "
                          "WHERE received_ts >= ? GROUP BY platform", (since,))}
            n, mids, avail, last = con.execute("SELECT COUNT(*), COUNT(DISTINCT match_id), SUM(available), MAX(logged_ts) "
                                               "FROM ml_forecasts").fetchone()
            out = {"exists": True, "size_mb": round(moneyline._store_mb(), 2), "cap_mb": moneyline.SNAPSHOT_MAX_MB,
                   "quote_rows_total": total, "quotes": quotes,
                   "forecasts": {"rows": n, "matches": mids, "available": int(avail or 0), "last_logged": last}}
        finally:
            con.close()
    _SNAPC.update(at=time.time(), data=out)
    return out


def moneylines_status():
    """Admin: each source's health, the snapshot store, and how well markets link to canonical matches."""
    out = {"research": RESEARCH, "model": ml_model_state()}
    try:
        import moneyline
        out["sources"] = moneyline.status()
        b = moneyline.board()
        both = [m for m in b if m["platforms"].get("polymarket") and m["platforms"].get("kalshi")]
        out["links"] = {
            "matches": len(b), "linked": sum(1 for m in b if m["match_id"]),
            "unlinked": sum(1 for m in b if not m["match_id"]),
            "by_id_source": dict(collections.Counter(str(m["match_id"]).split(":")[0] for m in b if m["match_id"])),
            "on_both_platforms": len(both),
            "usable": {p: sum(1 for m in b if (m["platforms"].get(p) or {}).get("usable")) for p in moneyline.PLATFORMS},
            "usable_on_both": sum(1 for m in both if m["platforms"]["polymarket"].get("usable") and m["platforms"]["kalshi"].get("usable")),
            "baselines": dict(collections.Counter((m["baseline"] or {}).get("platform") or "unavailable" for m in b)),
            "disagreements": sum(1 for m in b if m["disagreement"]),
            "coherence_flags": sum(1 for m in b if (m["platforms"].get("kalshi") or {}).get("coherence_flag")),
            "unlinked_examples": [f"{m['teams']['a']['name']} vs {m['teams']['b']['name']}: {m.get('link_reason')}"
                                  for m in b if not m["match_id"]][:15]}
    except Exception as e:
        out["error"] = f"moneyline: {type(e).__name__}: {str(e)[:200]}"
    try:
        out["snapshots"] = _snapshot_counts()
    except Exception as e:
        out["snapshots"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    try:
        import matchid
        out["matchid"] = {"ready": matchid.ready(), "sources": matchid.status(), "store": matchid.link_stats()}
    except Exception as e:
        out["matchid"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    return out


_MLE = {"at": 0.0, "forward": None, "error": None, "busy": False, "took_s": None}
_MLE_LOCK = threading.Lock()
_MLE_SUMMARY = {}


def _ml_eval_forward():
    t0 = time.time()
    try:
        import ml_eval
        import moneyline
        path = str(moneyline.db_path())
        # light copy (teams + results, no player rows) covering EVERY snapshot match: from the oldest snapshot start
        # (- 2 days) plus each linked hltv:<id>, so the cumulative cohort never shrinks to a rolling 60-day window
        oldest, ids = ml_eval.forward_span(path)
        since = (datetime.fromtimestamp(oldest, timezone.utc).date() - timedelta(days=2)) if oldest else None
        hl = ml_eval.load_hltv_recent(60, since=since, matchids=ids)
        _MLE.update(forward=ml_eval.forward_eval(path, hl), error=None)
    except Exception as e:
        _MLE["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        _MLE.update(at=time.time(), busy=False, took_s=round(time.time() - t0, 1))


def ml_eval_admin(refresh=False):
    """Admin: the frozen historical evaluation (ml_eval_results.json without its per-match rows) plus the forward cohort
    from the live snapshots, recomputed in a background thread at most every 30 min (or on ?refresh=1)."""
    if not _MLE_SUMMARY:
        try:
            with open(BASE / "ml_eval_results.json", encoding="utf-8") as f:
                d = json.load(f)
            _MLE_SUMMARY.update({k: v for k, v in d.items() if k != "polymarket_rows"},
                                polymarket_rows_n=len(d.get("polymarket_rows") or []))
        except Exception as e:
            _MLE_SUMMARY["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    with _MLE_LOCK:
        if not _MLE["busy"] and (refresh or time.time() - _MLE["at"] > 1800):
            _MLE["busy"] = True
            threading.Thread(target=_ml_eval_forward, daemon=True, name="ml-eval-forward").start()
    return {"results": _MLE_SUMMARY, "model": ml_model_state(),
            "forward": {"computing": _MLE["busy"], "computed_at": datetime.fromtimestamp(_MLE["at"], timezone.utc).isoformat(timespec="seconds")
                        if _MLE["at"] else None, "took_s": _MLE["took_s"], "error": _MLE["error"], "result": _MLE["forward"]}}


REQ_TIMES = collections.deque(maxlen=300)
SEARCH_TIMES = collections.deque(maxlen=3000)   # server-side seconds per search: request received -> response sent
MEMBER_GRADES = [0]     # member grades running right now (the board steps aside while any are)
_MG_LOCK = threading.Lock()
_BOARD_BUSY = threading.Lock()   # while members are grading, only one board grade runs at a time


def members_idle(max_wait=45):
    """Wait until no member grade is running (at most `max_wait` - then one board grade goes
    through, so the board never freezes during a rush). Quiet site: no wait at all."""
    t0 = time.time()
    while time.time() - t0 < max_wait:
        if MEMBER_GRADES[0] <= 0:
            return
        time.sleep(2)


BOARD_RESCAN_S = 60                # board pass: re-read the feeds for moved / new lines this often (audit 21)


def current_feed_row(r):
    """The feed's current row with r's id (in memory, no network), tagged with that feed's fetch time and read meta - the
    snapshot this grade is actually made from (audit 21: the quote said the current fetch time for an older line). None
    when the line is no longer listed."""
    bk = r.get("book") or "underdog"
    try:
        b = prizepicks.board() if bk == "prizepicks" else underdog.board()
    except Exception:
        return r                                      # the feed cache is unreadable: grade the pass's own snapshot
    cur = next((x for x in b["rows"] if x.get("id") == r.get("id")), None)
    if cur is None:
        return None
    at = b.get("at")
    return dict(cur, _board_at=(datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")
                                if isinstance(at, (int, float)) and at else (at or None)),
                _feed_meta=feed_meta(bk, b))


_SLIP_SETTLED = [0.0]
_DIAG = {}
_DIAG_LOCK = threading.Lock()       # guards _DIAG (data, at)
# health-9 (qa-1210): the build (diagnostics.build_from_log, ~180 s live) runs in ONE background thread, never inside the request: a
# read of /admin/diagnostics.json answered nothing for 180 s and timed out at the proxy (RUNBOOK known issue since 2026-10-29). An
# older copy is served at once with its age while the next one builds; the first read waits up to DIAG_FIRST_WAIT_S, then says it
# is building (202); ?fresh=1 waits for a build that started after it asked (up to DIAG_FRESH_WAIT_S).
_DIAG_BUILD = {"thread": None, "started": None, "error": None}
_DIAG_BUILD_LOCK = threading.Lock()
DIAG_MAX_AGE_S = 600
DIAG_FIRST_WAIT_S = 20.0
DIAG_FRESH_WAIT_S = 900.0


def _diag_run():
    import diagnostics
    try:
        data = diagnostics.build_from_log(picklog, slip_batches.read())
        with _DIAG_LOCK:
            _DIAG.update(data=data, at=time.time())
        _DIAG_BUILD["error"] = None
    except Exception as e:                              # noqa: BLE001 - the last good copy stays; the error is named on the route
        _DIAG_BUILD["error"] = type(e).__name__
        sys.stderr.write(f"  diagnostics build: {type(e).__name__}: {str(e)[:300]}\n")


def diag_build(after=None):
    """Start the background diagnostics build unless one runs (single flight) -> its thread. after: a running build that started
    before this time does not count (?fresh=1 wants data read after it asked): a new one starts once that one ends."""
    while True:
        with _DIAG_BUILD_LOCK:
            t = _DIAG_BUILD.get("thread")
            if t is None or not t.is_alive():
                t = threading.Thread(target=_diag_run, name="diag-build", daemon=True)
                _DIAG_BUILD.update(thread=t, started=time.time())
                t.start()
                return t
            if after is None or (_DIAG_BUILD.get("started") or 0) >= after:
                return t
        t.join()                                        # an older build: let it finish first (one build at a time, lock not held)


def board_gradable(feeds, now_ts=None):
    """The board loop's per-row gate (audit 2026-11-05 B1): r -> may this row be (re)graded now. A feed with no good
    read for FEED_GRADE_MAX_S (or none at all) has its lines skipped, so they keep their last BOARD grade (transient
    failures never change grades); the other feed keeps grading. Underdog alternates stay ungraded."""
    current = {bk_: feed_current(fb_, now_ts) for bk_, fb_ in feeds.items()}

    def gradable(r, now_):
        # Compare instants, including feeds whose start uses an offset.
        start = comparison._ts(r.get("start")) if r.get("start") else None
        clock = comparison._ts(now_) if start else None
        if start and start.tzinfo and clock and clock.tzinfo:
            scheduled = start > clock
        else:
            scheduled = not r.get("start") or str(r["start"]) > str(now_)
        # A pass can span more than one feed generation. current_feed_row
        # stamps the row it actually fetched, which can be newer or stale.
        fresh = (feed_current({"at": r["_board_at"]}, now_ts) if "_board_at" in r
                 else current.get(r.get("book") or "underdog", True))
        return scheduled and fresh and (not r["alt"] or r.get("book") == "prizepicks")
    return gradable


def _current_cs2_feeds():
    """Read the current board caches independently. A failed source can
    neither erase its last grades nor stop a healthy book being refreshed."""
    out = {}
    for book, read in (("underdog", underdog.board), ("prizepicks", prizepicks.board)):
        try:
            b = read()
            if isinstance(b, dict) and isinstance(b.get("rows"), list):
                out[book] = b
        except Exception:
            traceback.print_exc()
    return out


def _shadow_row(r, g, v, row, *, pb=None):
    """audit-1215 #1 / #50: the stored row of a sr-bo3-2 shadow grade (grade_display.shadow_board_row: no side, chance,
    letter or stake) plus the model version / match of the grade it hides (regrade order, started-match drop). No
    player_id / nick: those make other_anchor / ud_id_map read a hidden shadow row (they skip rows without them)."""
    out = grade_display.shadow_board_row(r, g, v, time.time(), row.get("graded_at"))
    out.update({k: row.get(k) for k in ("graded_model", "match_start")})
    if (pb or {}).get("data_source") == "hltv":
        import cs2_research_listings
        cs2_research_listings.bind(out, r, row, pb)
    return out


def _try_cs2_portraits():
    """Start the existing image warmer from an already-built board, once per boot."""
    try:
        if not ui_v3.ui_v3_default():
            return True
        import img_index
        return img_index.warm_cs2(sys.modules[__name__])
    except Exception:
        return False  # optional artwork must never interrupt grading


def _cs2_upkeep(players):
    """Optional periodic reads only. Forecasts and pick logs stay on the grading pass."""
    from cs2_board_cycle import cycle
    try:
        cycle.phase("clock", support=True)
        from forecast_feedback import event_clock
        event_clock.record("hltv", Path(picklog.DB).parent, hltv._connect)
    except Exception:
        traceback.print_exc()
    cycle.phase("roles", support=True)
    try:                                      # roles: the HLTV scraper's tables (30 min), then Liquipedia
        roles.refresh_hltv()
    except Exception:
        traceback.print_exc()
    cs2_roles.maybe_refresh()                 # display-only stat roles: daily, in a background thread; never raises
    try:
        roles.refresh(players)
    except Exception:
        traceback.print_exc()
    cycle.phase("settlement", support=True)
    try:                                      # shadow batches: settle finished ones (each once, durable) every 30 min
        if time.time() - _SLIP_SETTLED[0] > 1800:
            _SLIP_SETTLED[0] = time.time()
            slip_batches.settle_all(slip_batches.leg_result_from_picks(picklog.settlement_rows()))
    except Exception:
        traceback.print_exc()
    cycle.phase(None, support=True)


def _cs2_ungraded_since(before):
    """Peek only at newer successful in-memory reads. No fetch, failed-read retry or polling of the DB."""
    now = datetime.now(timezone.utc).isoformat()
    for book, live in (("underdog", underdog._BOARD), ("prizepicks", prizepicks._S)):
        stamp = live.get("at") or 0
        if stamp <= before.get(book, 0) or live.get("error") or live.get("held"):
            continue
        if book == "prizepicks":
            status = live.get("status") or {}
            if status.get("ok") is not True or not status.get("last_ok"):
                continue
            active = status["last_ok"]
        else:
            active = stamp
        if not feed_current({"at": active}):
            continue
        eligible = board_gradable({book: {"at": active}})
        for row in live.get("rows") or ():
            if not row.get("id") or not eligible(row, now):
                continue
            g = BOARD.get(row["id"])
            if not g or (g.get("graded_line") is not None and g["graded_line"] != row.get("line")) or side_opened(g, row):
                return True
    return False


def board_forever():
    """Grade every Underdog CS2 line in the background (gives way to members), so the Board tab is
    instant. Each graded line is also logged (test=2: not a member's pick) so it settles and the
    grader can be measured on a large, unbiased set of real lines."""
    from cs2_board_cycle import cycle
    _board_load()                                     # last grades show right away after a restart
    images_started = _try_cs2_portraits()
    time.sleep(20)
    try:                                              # lu-1 (SCOUT_LINE_USUAL): line vs usual + reason, its own thread every
        import cs2_line_usual                         # few minutes; weight 0, display + side store only
        cs2_line_usual.start(line_usual_rows, hist_fn=lambda x_: __import__("workspace_api").line_usual_inputs(sys.modules[__name__], x_),
                             ready_fn=lambda: WARM_START["finished"], seen_fn=lambda: dict(LINE_USUAL_SEEN),
                             # lc-4 item 8: a bounded recompute of rows left with no answer (the card's shared HLTV-year read)
                             warm_fn=lambda x_: __import__("workspace_api").line_usual_inputs(sys.modules[__name__], x_, warm=True))
    except Exception:
        traceback.print_exc()
    try:                                              # ct-1204 (SCOUT_CARD_WARM): the CS2 cards' HLTV years stay read before members
        threading.Thread(target=__import__("workspace_api").card_warm_forever, args=(sys.modules[__name__],),  # open them; display only
                         kwargs={"ready": lambda: WARM_START["finished"]}, name="card-warm", daemon=True).start()
    except Exception:
        traceback.print_exc()
    while True:
        began_at = time.time()
        before = {}
        if not images_started:
            images_started = _try_cs2_portraits()
        try:
            # both platforms' lines, each graded at its own line and market type with the same pipeline (same
            # projection for the same player / match / stat / maps and model version; only the line differs)
            cycle.phase("feed")
            feeds = {"underdog": underdog.board(wait=True), "prizepicks": prizepicks.board(wait=True)}
            before = {k: (v.get("ingested_at") or v.get("at") or began_at) for k, v in feeds.items()}
            if os.environ.get("SCOUT_CLOSING_LINES") == "1":  # closing lines are captured with no member online too
                for bk_ in ("underdog", "prizepicks"):
                    try:
                        graded_board(bk_)
                    except Exception:
                        pass
            cycle.phase("grading")
            pass_meta = {bk_: feed_meta(bk_, fb_) for bk_, fb_ in feeds.items()}     # pl-2 anchors: the graded snapshot
            rows = feeds["underdog"]["rows"] + feeds["prizepicks"]["rows"]
            now = datetime.now(timezone.utc).isoformat()
            # Underdog alternates stay ungraded (as before); PrizePicks goblin / demon are their own markets and are graded
            # a line that moved since its grade is regraded at once (its grade was for another line - 2026-10-11 audit)
            # audit 55: so is a line whose platform now offers the Under it was graded without
            moved = lambda r: (((BOARD.get(r["id"]) or {}).get("graded_line") is not None
                                and float(BOARD[r["id"]]["graded_line"]) != float(r.get("line") or -1))
                               or side_opened(BOARD.get(r["id"]), r))
            # audit 2026-11-05 B1: lines of a feed with no good read for FEED_GRADE_MAX_S are not graded as current (last grade kept)
            gradable = board_gradable(feeds)
            todo = [r for r in rows if gradable(r, now)
                    and (time.time() - (BOARD.get(r["id"]) or {}).get("at", 0) > BOARD_EVERY or moved(r))]
            # lines from an older model version first, then soonest matches; one match's lines and each player's kills /
            # headshots back to back (the second grade of a player is served from his warm data)
            stale = lambda r: (BOARD.get(r["id"]) or {}).get("graded_model") != picklog.MODEL_VERSION
            todo.sort(key=lambda r: (not moved(r), not stale(r), r.get("start") or "9", str(r.get("matchup") or ""),
                                     str(r.get("player") or "").lower(), r.get("prop") or ""))

            # Private prospective measurements. No new network calls or member-path work.
            round_pairs = []
            round_single = []
            position_pairs, position_single = [], []
            score_pairs = []
            cs2_first_packets = []
            def one(r):
                members_idle()                            # members first, but the board never stalls
                # audit 21: the row as the feed has it NOW (the pass's snapshot can be minutes or hours old while members
                # grade): graded at its current line / sides / start, skipped when it left the feed or its match started
                r = current_feed_row(r)
                if r is None or not gradable(r, datetime.now(timezone.utc).isoformat()):
                    return
                # PrizePicks goblin / demon are their own markets (their sides: the feed's, prizepicks.directions); promo and
                # standard grade as standard
                lt = r.get("odds_type") if r.get("book") == "prizepicks" and r.get("odds_type") in ("goblin", "demon") else "standard"
                try:
                    if MEMBER_GRADES[0] > 0:              # members still busy: one board grade at a time
                        with _BOARD_BUSY:
                            res = cs2_scout.grade(r["player"], r["line"], r["prop"], lt, scope=r.get("scope") or "12", team_hint=r.get("team"), opponent=r.get("opponent") or None,
                                                  match_start=r.get("start"), faceit_key=faceit_key(), background=True, light=True,
                                                  less_available=r.get("under_available"))
                    else:
                        res = cs2_scout.grade(r["player"], r["line"], r["prop"], lt, scope=r.get("scope") or "12", team_hint=r.get("team"), opponent=r.get("opponent") or None, faceit_key=faceit_key(),
                                              match_start=r.get("start"), background=True, light=True,
                                              less_available=r.get("under_available"))
                    if res.get("error"):
                        old = BOARD.get(r["id"]) or {}
                        if old.get("side") and (old.get("nf_retries") or 0) < 3:   # a graded line is not dropped on one failed
                            _publish_cs2_grade(r, dict(old, at=time.time() - BOARD_EVERY + HLTV_RETRY, nf_retries=(old.get("nf_retries") or 0) + 1))
                            return                                                 # context build (BO3.gg blip): tried again soon
                        _publish_cs2_grade(r, {"at": time.time(), "state": "NOT FOUND", "reason": res["error"]})
                        return
                    if benched_hold(res.get("player_block")):    # av-cs2-1: benched on his own team - held, not logged
                        _publish_cs2_grade(r, avail_hold_row(r, res.get("player_block") or {}))
                        return
                    v = verdict(res.get("grade"))
                    g = res.get("grade") or {}
                    kept = keep_last_hltv_grade(BOARD.get(r["id"]), g, r)
                    if kept:
                        _publish_cs2_grade(r, kept)
                        return
                    if grade_transient(g):                # nothing to keep: the line waits (hidden) and is tried again soon -
                        _publish_cs2_grade(r, outage_placeholder(BOARD.get(r["id"]), r, g=g))   # never an old-pipeline / fallback-odds grade for a transient reason
                        return
                    pb = res.get("player_block") or {}
                    if (r.get("scope") or "12") == "123":   # display only: his Maps 1-3 record (never a grade input)
                        try:
                            pb["recent_form_123"] = records.maps123_record(pb, r["line"], "headshots" if r["prop"] == "hs" else "kills")
                        except Exception:
                            traceback.print_exc()
                    rf = comparison.record_for_scope(pb, r.get("scope"))   # the line's own maps - never Maps 1-2 for Map 1
                    fw = ((pb.get("overall") or {}).get("form_windows") or {}).get("3m") or {}
                    row = {"at": time.time(), "graded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                      "player_id": (pb.get("player") or {}).get("id"),     # BO3.gg id: Underdog -> player map
                                      "match_start": (res.get("next_match") or {}).get("start"),   # comparison audit
                                      # match headers + compact rows (UI 2026-10-09)
                                      "event": (res.get("next_match") or {}).get("event"), "bo": (res.get("next_match") or {}).get("bo"),
                                      "maps_known": ((res.get("next_match") or {}).get("maps") or [])[:3],
                                      "dstat": comparison.data_status(res.get("grade") or {}, v),
                                      "source": comparison.source_label(res.get("grade") or {}),
                                      # why the stake is below what its chance earns + any member warning (display only)
                                      "cap_grade": stake_cap_reasons(g, v, source=odds_selected(res.get("odds"))), "warn": has_warning(g),
                                      # ua-1: the smallest stake cap among the grade flags for the verdict's side (a 0-unit
                                      # letter's shown stake respects it); internal, never in a payload
                                      "ua_cap": units_all.flag_cap(g, v.get("side")),
                                      "graded_line": r["line"], "graded_model": picklog.MODEL_VERSION,   # slips: exact line + model
                                      "grade": v.get("grade"), "side": v.get("side"), "p": v.get("p"),
                                      "model_outcomes": copy.deepcopy(g.get("probs_raw")),
                                      # the exact distribution behind this grade (grader.py "dist", display only, server side: never
                                      # in a member payload - protect_recipe): the workspace reads another book's line from it
                                      # (line_chance.cs2_at), never a new model or a shrink
                                      "dist": line_chance.compact_dist(g.get("dist")),
                                      # performance-model projection: no line-dependent gap-trust shift or margin, so another
                                      # line is a plain read of the same distribution (audit follow-up B1, line_chance.cs2_at)
                                      "perf_on": not str(g.get("projection_source") or "legacy").startswith("legacy"),
                                      "units": v.get("units"), "proj": g.get("lambda_final"), "state": v.get("state"),
                                      "reason": v.get("reason"), "nick": (pb.get("player") or {}).get("nick"),
                                      # projection minus the line (the cut the grade uses since the 2026-10-07 continuity fix)
                                      "edge": round(g["lambda_final"] - r["line"], 2) if g.get("lambda_final") is not None else None,
                                      **_board_l10(rf, r),
                                      "hs_pct": fw.get("hs_pct"), "p_win": (g.get("detail") or {}).get("p_win"),
                                      "snip": pb.get("sniping_equiv"), "awp_note": pb.get("awp_note"),
                                      "own_teams": [t for t in (pb.get("profile_team"), pb.get("current_team")) if t],
                                      "role_benched": role_benched(pb),   # role tag only (display): benched = no role
                                      "market": g.get("market_quality"),
                                      "team_name": pb.get("playing_for") or pb.get("current_team"),
                                      "opp_name": (res.get("next_match") or {}).get("opponent"),
                                      "match_slug": (res.get("next_match") or {}).get("slug"),   # exact match id (settling slips)
                                      # the pick log's match key (picklog.pick_row: a match only HLTV has is logged as
                                      # hltv-<HLTV match id>). 2026-10-21 bug: Studio legs on such matches carried slug None
                                      # and never settled. Kept apart from match_slug, whose None still means "match by the
                                      # start time" for the card stake / anchor lookups (unchanged).
                                      "settle_slug": _settle_slug(res.get("next_match") or {}),
                                      "tonight": (pb.get("_env") or {}).get("tonight"),   # LAN / online (match table projections)
                                      "book": r.get("book") or "underdog", "line_type": lt,
                                      # the sides the feed offered when this grade was made (display: "no longer offered")
                                      "graded_sides": {"under": r.get("under_available"), "over": r.get("over_available")},
                                      # display gd-1 (owner 2026-10-15): model grade / stake reason / availability, separate
                                      **grade_display.annotate(g, v)}
                    # audit-1215 #1: a sr-bo3-2 shadow grade is never stored as a member row, not even while the steps
                    # below run (a board build in that window published its side / chance / letter / stake); #50: it
                    # carries its model / match so it is not regraded first as an "older model" after every restart
                    _publish_cs2_grade(r, _shadow_row(r, g, v, row, pb=pb) if grade_display.bo3_shadow(g) else row)
                    res["verdict"] = v
                    try:                                  # the hub card's copy of the classic card's panels (display only,
                        import cs2_card_ctx               # memory only; never a grade input - cs2_card_ctx.py)
                        cs2_card_ctx.put(r["id"], cs2_card_ctx.build(res))
                    except Exception:
                        traceback.print_exc()
                    try:                                  # immutable comparison snapshot (changes only) + the row's evidence
                        ub = underdog.board()
                        pnl = comparison.panel(res, ub["rows"] + prizepicks.board()["rows"], board_at=ub.get("at"), id_map=ud_id_map(ub["rows"]))
                        if not grade_transient(g):            # an outage grade is no evidence of a changed forecast
                            comparison.snapshot(res, pnl, picklog.MODEL_VERSION)
                        if pnl:
                            row.update(support=(pnl["supports"] or [None])[0], concern=pnl["concern"])
                    except Exception:
                        traceback.print_exc()
                    # the platform and the provider's market id travel with the logged forecast (one row per platform)
                    res["book"] = {"book": r.get("book") or "underdog", "market_id": r.get("market_id") or r.get("id"),
                                   "market": r.get("market"), "odds_type": lt,
                                   # 2026-10-23: the platform's listed start for this line (picklog schedule_obs - the
                                   # original scheduled start and any re-listing; the reschedule rule's evidence)
                                   "start": r.get("start"),
                                   # 2026-10-15 measurement only (never a grade input): the quote this forecast was graded
                                   # on - per-side prices / payouts, the feed's own market type (PrizePicks 'promo' = a
                                   # boosted standard line), the sides offered, the provider's update time and the board's
                                   # fetch time - so a line's use as a market anchor can be checked against its pricing
                                   "quote": {"price_over": r.get("price_higher"), "price_under": r.get("price_lower"),
                                             "payout_over": r.get("higher"), "payout_under": r.get("lower"),
                                             "feed_odds_type": r.get("odds_type") or ("alt" if r.get("alt") else "standard"),
                                             "over_available": r.get("over_available"), "under_available": r.get("under_available"),
                                             "updated_at": r.get("updated_at"), "board_at": r.get("_board_at") or board_at_iso(r.get("book") or "underdog")}}
                    try:                                  # pl-2 anchor inputs (shadow measurement only), atomically now
                        bk1 = r.get("book") or "underdog"
                        nm1 = res.get("next_match") or {}
                        oq, oy = other_anchor(bk1, (pb.get("player") or {}).get("id"), nm1.get("slug"), comparison._ts(nm1.get("start")),
                                              r["prop"], r.get("scope") or "12")
                        res["book"]["quote"]["anchors"] = {"target": quote_record(bk1, r, r.get("_feed_meta") or pass_meta.get(bk1)), "other": oq, "other_reason": oy,
                                                           "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                    except Exception:
                        traceback.print_exc()
                    if not grade_transient(g):                # never logged as a forecast of the live model (calibration cohorts)
                        perf_shadow.attach(res, r)            # fh-1 shadow (full history), logged beside it - never a live input
                        try:
                            # Board log only; this copy never reaches the grader, price selection or member view.
                            try:
                                import cs2_roster_observation
                                log_result = cs2_roster_observation.for_log(res)
                            except Exception:
                                log_result = res
                            picklog.log_async(log_result, v, test=2)
                            if not grade_display.bo3_shadow(g):
                                from forecast_feedback import cs2_rounds
                                # Local to one worker invocation. Never infer this producer's
                                # rows from the size of a queue shared with the other workers.
                                current = []
                                cs2_rounds.collect(current, res, v, picklog.MODEL_VERSION)
                                if len(current) == 2 and current[0].get("missing") == "missing_replay":
                                    from forecast_feedback import cs2_new_opponent
                                    cs2_new_opponent.extend(current, 0, res, picklog.MODEL_VERSION)
                                round_pairs.extend(current[:max(0, 2500 - len(round_pairs))])
                                singles = []
                                if res["book"].get("book") == "underdog":
                                    from forecast_feedback import esports_single
                                    esports_single.collect(singles, res, v, picklog.MODEL_VERSION)
                                    round_single.extend(singles[:max(0, 2500 - len(round_single))])
                                if len(current) == 1 or singles:
                                    from forecast_feedback import cs2_veto_marginals
                                    if len(current) == 1 and len(position_pairs) <= 2498:
                                        local_positions = []
                                        cs2_veto_marginals.collect(local_positions, res, current[0], picklog.MODEL_VERSION)
                                        position_pairs.extend(local_positions)
                                        if local_positions:
                                            import cs2_member_positions
                                            cs2_member_positions.capture(row, r, local_positions)
                                    if singles:
                                        cs2_veto_marginals.collect(position_single, res, singles[0], picklog.MODEL_VERSION)
                                if len(current) >= 2:
                                    from forecast_feedback import cs2_matchup
                                    cs2_matchup.first(cs2_first_packets, current, res, picklog.MODEL_VERSION)
                        except Exception:
                            traceback.print_exc()
                        if not grade_display.bo3_shadow(g):
                            try:
                                from forecast_feedback import cs2_score_mixture
                                cs2_score_mixture.collect(score_pairs, res, v, picklog.MODEL_VERSION)
                            except Exception:
                                traceback.print_exc()
                    if grade_display.bo3_shadow(g):
                        # sr-bo3-2: a BO3.gg-route projection is logged exactly as above but never shown - the stored row has
                        # no side, so the board, slips, compare table and content book skip the line (admin sees it as SHADOW)
                        _publish_cs2_grade(r, _shadow_row(r, g, v, row, pb=pb))
                except Exception:
                    traceback.print_exc()
                if len(BOARD) % 10 == 0:
                    _board_save()

            # audit 21: a live queue, not a frozen list - every BOARD_RESCAN_S the feeds (in memory) are re-read and lines
            # that moved, opened the Under or were first posted since the pass began go to the front, so they are not
            # hidden until the whole pass ends (each line at most 3 times a pass)
            q_, lk_, seen_ = collections.deque(todo), threading.Lock(), {}
            queued_, scan_ = {r["id"] for r in todo}, [time.time()]

            def next_row():
                with lk_:
                    if time.time() - scan_[0] >= BOARD_RESCAN_S:
                        scan_[0] = time.time()
                        now_ = datetime.now(timezone.utc).isoformat()
                        current_feeds = _current_cs2_feeds()
                        cur = [line for fb in current_feeds.values() for line in fb["rows"]]
                        current_ok = board_gradable(current_feeds)
                        # only a line whose line / Under differs from what this pass already tried (a failed regrade
                        # is not retried in a loop - the next pass does that)
                        front = [r for r in cur if r["id"] not in queued_ and current_ok(r, now_) and len(seen_.get(r["id"], ())) < 3
                                 and (r.get("line"), r.get("under_available")) not in seen_.get(r["id"], ())
                                 and (r["id"] not in BOARD or moved(r))]
                        for r in reversed(front):
                            q_.appendleft(r)
                            queued_.add(r["id"])
                    if not q_:
                        return None
                    r = q_.popleft()
                    queued_.discard(r["id"])
                    seen_.setdefault(r["id"], set()).add((r.get("line"), r.get("under_available")))
                    return r

            def work(_):
                while True:
                    r = next_row()
                    if r is None:
                        return
                    one(r)

            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(BOARD_WORKERS, thread_name_prefix="board") as ex:
                list(ex.map(work, range(BOARD_WORKERS)))
            # a line that left the feed / whose match started is dropped (no endless 10 s retry pause, no unbounded board)
            # A newly priced offer can appear, be picked up by next_row
            # and finish grading after the initial snapshot. Do not drop
            # that grade just because it was absent at pass start.
            cycle.phase("commit")
            prune_board(_current_cs2_feeds())
            _board_save()
            cycle.phase("feedback")
            try:
                from forecast_feedback import esports_single
                round_single.extend(position_single[:max(0, 2500 - len(round_single))])
                single = esports_single.finish(round_single, picklog.DB)
                if single:
                    print("cs2 one-side opportunity", single, flush=True)
            except Exception as exc:
                print("cs2 one-side opportunity error", type(exc).__name__, flush=True)
            try:
                from forecast_feedback import cs2_rounds
                round_pairs.extend(position_pairs[:max(0, 2500 - len(round_pairs))])
                recorded = cs2_rounds.finish(round_pairs, picklog.DB)
                if recorded:
                    print("cs2 opportunity", recorded, flush=True)
            except Exception as exc:
                print("cs2 opportunity error", type(exc).__name__, flush=True)
            try:
                from forecast_feedback import cs2_score_mixture
                measured = cs2_score_mixture.finish(score_pairs, picklog.DB)
                if measured:
                    print("cs2 score mixture", measured, flush=True)
            except Exception as exc:
                print("cs2 score mixture error", type(exc).__name__, flush=True)
            try:
                from forecast_feedback import cs2_matchup
                trial = cs2_matchup.finish(cs2_first_packets, score_pairs, position_pairs, picklog.DB)
                if trial:
                    print("cs2 round share", trial, flush=True)
            except Exception as exc:
                print("cs2 round share error", type(exc).__name__, flush=True)
            # Copy just the names needed by the periodic worker. It cannot
            # overwrite a quote, retain a pass or queue a second full slate.
            players = [((BOARD.get(r["id"]) or {}).get("nick") or r.get("player"),
                        (BOARD.get(r["id"]) or {}).get("team_name") or r.get("team")) for r in rows]
            cycle.support(lambda current=players: _cs2_upkeep(current))
            cycle.phase("slips")
            try:                                      # rebuilt builder, shadow only: fixed hourly batches (slip_batches.py)
                slip_batches.maybe_batch(board_payload()["rows"], picklog.MODEL_VERSION)
            except Exception:
                traceback.print_exc()
            try:                                      # the builder's own record: each new recommended slip, once
                slips.log_recommended(board_payload()["rows"], picklog.MODEL_VERSION)
            except Exception:
                traceback.print_exc()
        except Exception:
            traceback.print_exc()
        # lines waiting on the HLTV database (kept grades / placeholders) are tried again within seconds, not after a full pass
        pause = 10 if any(v.get("hltv_retry") for v in list(BOARD.values())) else 60
        cycle.idle(pause, time.sleep, lambda: bool(before) and _cs2_ungraded_since(before))


def cleanup():
    """Keep the volume from filling: slim/compress old files, drop stale ones."""
    try:
        freed = prune() + cs2_scout.prune_misc()
        try:
            import hltv_store
            hltv_store.prune()                   # stored HLTV answers older than 14 days
        except Exception:
            pass
        STORAGE["freed_mb"] = round(STORAGE["freed_mb"] + freed / 1e6, 1)
        STORAGE["last_cleanup"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        traceback.print_exc()


def preload_forever():
    """Grade every rostered player of every upcoming match once, so members' look-ups hit
    saved data. Matches with a Polymarket market first (those get prop lines), then by start."""
    warmed = {}   # slug -> time loaded
    while True:
        cleanup()
        try:
            b = CS2Data(background=True)
            try:
                slate = cs2_scout.slate(b, PRELOAD_HOURS)
                try:
                    events = upcoming_events()
                    for m in slate:
                        m["pm"] = match_odds(m["team1"], m["team2"], events).get("found", False)
                except Exception:
                    for m in slate:
                        m["pm"] = False
                slate.sort(key=lambda m: (not m["pm"], m["start"] or ""))
                queue = []
                for m in slate:
                    for side, other in (("team1", "team2"), ("team2", "team1")):
                        try:
                            roster = [p for p in (b.team(m[side + "_slug"]).get("players") or [])
                                      if not p.get("is_coach")]
                        except Exception:
                            continue
                        queue += [(p["nickname"], p["slug"]) for p in roster]
            finally:
                b.close()
            # settlement runs in its own thread (settle_forever, audit 2026-11-28): a slow or failing slate no longer
            # delays or skips it
            for nick, slug in queue:
                if time.time() - warmed.get(slug, 0) < REFRESH_AFTER:
                    continue
                PRELOAD_STATUS["current"] = nick
                try:
                    cs2_scout.grade(nick, 20.5, slug=slug, faceit_key=None, background=True)
                    warmed[slug] = time.time()
                    mark_warm(slug, nick)
                except Exception:
                    PRELOAD_STATUS["errors"] += 1
                PRELOAD_STATUS["players_ready"] = sum(1 for t in warmed.values() if time.time() - t < REFRESH_AFTER * 2)
            PRELOAD_STATUS["current"] = None
            PRELOAD_STATUS["last_pass"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        except Exception:
            traceback.print_exc()
            PRELOAD_STATUS["errors"] += 1
        time.sleep(PRELOAD_EVERY)


SETTLE_EVERY = 15 * 60       # seconds between settlement passes (its own thread since audit 2026-11-28)
_SETTLE_LOCK = threading.Lock()


def settle_pass():
    """One settlement pass (picklog.settle), at most one at a time - the loop and /admin/settle_now share this lock.
    Returns the number settled, or None when another pass is already running."""
    if not _SETTLE_LOCK.acquire(blocking=False):
        return None
    try:
        sb = CS2Data(background=True)
        try:
            n = picklog.settle(sb, cs2_scout.map_rows)
        finally:
            sb.close()
        PRELOAD_STATUS["settled_last_pass"] = n
        PRELOAD_STATUS["settle_last_pass"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return n
    finally:
        _SETTLE_LOCK.release()


def settle_forever():
    """Settlement on its own cadence (audit 2026-11-28): it used to run once per preload pass, after the slate fetch, so its
    interval was the time to regrade every rostered player plus 30 minutes, and a slate / team read that raised skipped it
    for the whole pass. Results are unchanged - only when they are looked for."""
    while True:
        try:
            settle_pass()
        except Exception:
            traceback.print_exc()
            PRELOAD_STATUS["settle_errors"] = PRELOAD_STATUS.get("settle_errors", 0) + 1
        # This audit is independent of whether a member happened to track a
        # player. Its I/O stays on the settlement worker, outside requests.
        try:
            import cs2_hs_coverage
            cs2_hs_coverage.refresh()
        except Exception:
            traceback.print_exc()
        time.sleep(SETTLE_EVERY)


def faceit_key():
    """FACEIT_API_KEY from this process, else from the Windows user environment (setx)."""
    key = os.environ.get("FACEIT_API_KEY")
    if key or sys.platform != "win32":
        return key
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return winreg.QueryValueEx(k, "FACEIT_API_KEY")[0]
    except OSError:
        return None


def public(res):
    """What members see: drop admin-only details."""
    fi = res.pop("faceit_identity", None) or {}
    if not fi.get("show_to_members"):
        res.pop("faceit", None)
    res.pop("grader_inputs", None)
    res.pop("_h2h_rows", None)
    res.pop("_h2h_opp", None)
    res.pop("_regional_meta", None)
    (res.get("player_block") or {}).pop("_rf_kpr", None)
    (res.get("player_block") or {}).pop("_older_maps", None)
    (res.get("player_block") or {}).pop("_hltv_overall_tried", None)
    res.pop("_opp_roster", None)
    (res.get("player_block") or {}).pop("_env", None)
    for k in ("_match_env", "overall_env"):
        (res.get("player_block") or {}).pop(k, None)
    for k in ("_opp_rows", "_opp_rank"):
        (res.get("player_block") or {}).pop(k, None)
    rb = (res.get("player_block") or {}).pop("_rank_band", None)
    if rb and isinstance(res.get("hltv_context"), dict):
        # the one the grade used - on a copy: the context dict is hltv.context's cached answer, shared with later grades
        # (2026-10-13 audit: BO3.gg's band replaced the cached HLTV band)
        res["hltv_context"] = dict(res["hltv_context"], rank_band=rb)
    g_ = res.get("grade")
    if isinstance(g_, dict) and g_.get("odds_transient_reason"):
        g_["odds_transient_reason"] = _member_text(g_["odds_transient_reason"])   # reader text in words only
    res.pop("opponent_defense", None)      # shadow feature - admin log only until it is proven
    pb = res.get("player_block") or {}
    for r in pb.get("recent_maps") or []:
        r.pop("steam_id", None)
        r.pop("lineup", None)
    pb.pop("steam_id", None)
    try:                                   # display only: HS% of each last-10 series (owner 2026-10-20)
        series_hs(pb, (res.get("grade") or {}).get("prop"))
    except Exception:
        traceback.print_exc()
    try:                                   # the card's odds lines, from the full grade (before the recipe is stripped)
        res["odds_info"] = card_odds_info(res)
    except Exception:
        traceback.print_exc()
        res["odds_info"] = None
    if isinstance(res.get("odds"), dict):  # a member copy: the selection's audit fields (feed path, snapshot hash,
        od = dict(res["odds"])             # signature, query, ids) stay in the admin forecast log
        if isinstance(od.get("provenance"), dict):
            od["provenance"] = {k: od["provenance"][k] for k in _PROV_KEEP if k in od["provenance"]}
        res["odds"] = od
    protect_recipe(res)
    return res


# ---------------------------------------------------------------- keep the recipe private
# Members see inputs (stats, form, H2H, match, odds) and outputs (projection, chance, grade,
# units). The recipe - weights, constants, spread, multipliers, internal factors - never leaves
# the server (the page AND the raw API response), so the grader can't be copied from it.
KEEP_DETAIL = {"p_win", "p_map1", "p_map2", "maps_used", "role", "rank"}
_FLAG_RULES = (   # (starts with, member-friendly text or None = not shown)
    # owner 2026-10-16: no unsure labels on the member site - an outage / unconfirmed note is left out, never reworded
    ("OLD PROJECTION: the performance model is unavailable here (HLTV database unreachable", None),
    ("OLD PROJECTION", "Projection from the older model - the newer performance model has no HLTV data for this player or matchup"),
    ("CAP:", "Chance capped at 78% on kills props (big kill totals swing more than the model's spread)"),
    ("PROVISIONAL:", "Projection from BO3.gg history - HLTV has no history for this player"),
    ("Gate C: roster", None),
    ("Gate D: only", "Small sample of recent official maps - extra caution, unit size limited"),
    ("Thin data", "Small sample of recent official maps - extra caution, unit size limited"),
    ("Gate A", None), ("Heavy favourite", None), ("Underdog HS", None), ("Role unconfirmed", None),
    ("Support profile", None), ("Stack capped", None), ("Kills props beat", None),
    ("No moneyline", None), ("Only one moneyline", None),
    ("SOFT BOOK", "Thin betting market - unit size limited"),
    ("NO MARKET", "No betting market for this match - unit size limited"),
    ("STAND-IN", "Stand-in - playing for another team, unit size limited"),
    ("VETO UNCERTAINTY", None),
    ("FORM FIGHT", "FORM FIGHT - the player's recent record at this line disagrees - no units"),
    ("TAPE FIGHT", "TAPE FIGHT - the player's recent record at this line disagrees - small stake only"),
    ("0 units: SCOUT", "No upcoming match found - scouting view only"),
    ("0 units", None),
)
HLTV_NOT_CONNECTED = "Grading resumes in a few minutes - the Prop Board keeps each line's latest grade meanwhile"
HLTV_NOT_CONFIGURED = "Projection from the older model - the HLTV database is not configured on this server"
_REASONS = (("Gate A", "AWPer on a headshot prop"), ("Gate D", "No recent official maps to grade"),
            ("Gate C", "Not on this team's roster"), ("Missing", "Not enough data to grade"),
            ("Not in the team's current lineup", "Not in the team's current lineup"))     # av-cs2-1 hold


# ---------------------------------------------------------------- the odds a card's grade used (2026-10-13)
# market_odds.select picks ONE source per grade (Thunderpick first, else Polymarket, else the OddsPapi fallback) and
# records it in odds.provenance. Members are told which one, what market / scope it is, why Thunderpick was not used,
# and how the odds act on THIS grade: on the performance model only the stake rule (market-quality cap) and the context
# win chance; on the older model the projection itself.
SOFT_TEXT_BOOKMAKER = "Bookmaker price - stake capped at {cap}U under the market-quality rule"
SOFT_TEXT_THIN = "Thin betting market - unit size limited"
_PROV_KEEP = ("selected", "source", "selection", "policy", "odds_policy", "market", "scope", "scope_basis",
              "scope_provider_confirmed", "series_format", "draws_possible", "team_is_a", "odds_team", "odds_opp",
              "implied_team_raw", "implied_opp_raw", "margin", "p_team", "p_opp", "method", "retrieved_at", "quote_age_s",
              "availability", "source_updated_at", "source_updated_note", "timezone_basis", "timezone_provider_confirmed",
              "match_url", "fallback_reason", "book")


def odds_selected(odds):
    """'thunderpick' / 'polymarket' / 'oddspapi' / None: the source that supplied THIS grade's win chance."""
    if not isinstance(odds, dict) or not odds.get("found"):
        return None
    sel = (odds.get("provenance") or {}).get("selected")
    if sel in ("thunderpick", "polymarket", "oddspapi"):
        return sel
    if odds.get("book") == "thunderpick":
        return "thunderpick"
    return "oddspapi" if odds.get("book") else "polymarket"


def _soft_text(f, src=None, book=None, cap=None):
    """The member text of a SOFT BOOK flag: a bookmaker price (Thunderpick / an OddsPapi book) is not a thin market."""
    cap = cap if cap is not None else _soft_cap()
    if src == "thunderpick" or (src is None and re.search(r"thunderpick", f, re.I)):
        return SOFT_TEXT_BOOKMAKER.format(cap=f"{cap:g}")
    if src == "oddspapi" or (src is None and re.search(r"bookmaker|oddspapi", f, re.I)):
        return (f"Bookmaker price ({book}) - stake capped at {cap:g}U under the market-quality rule" if book else
                SOFT_TEXT_BOOKMAKER.format(cap=f"{cap:g}"))
    return SOFT_TEXT_THIN


def _soft_cap():
    try:
        from grader import CONFIG
        return float(CONFIG["soft_market_cap"])
    except Exception:
        return 1.5


def _is_perf(g):
    return str((g or {}).get("projection_source") or "").startswith("perf") and ((g or {}).get("scope") or "12") in ("12", "1", "123")


_MAP_FORMULA = {3: "series chance p = q^2 (3 - 2q) for a per-map chance q",
                5: "series chance p = q^3 (10 - 15q + 6q^2) for a per-map chance q"}


def _map_basis_words(basis, bo=None):
    """How the grade's per-map chances came from the series price, in words. basis = detail.map_prob_basis: the grader's
    dict (grader.map_win_chance: series_win_chance, format 'bo1' / 'bo3' / 'bo5' / 'unknown - BO3 assumed', formula,
    assumption, kind) - read by its FORMAT field (2026-10-13 review: reading the dict as text matched its 'assumption'
    key and told every best-of-3 card 'format not known'); a plain string from an older record; None = a grade from
    before the grader recorded it (the best-of-3 inversion it always used, whatever the match format)."""
    if isinstance(basis, dict):
        fmt = str(basis.get("format") or "").strip().lower()
        formula = re.sub(r"^BO\d:\s*", "", str(basis.get("formula") or "")).strip()
        if fmt == "bo1":
            return "best-of-1: the map chance is the series chance"
        if fmt in ("bo3", "bo5"):
            return f"best-of-{fmt[2]} formula: " + (_MAP_FORMULA[int(fmt[2])] if not formula else
                                                    f"series chance {formula} for a per-map chance q")
        if fmt.startswith("unknown") or not fmt:
            return "format not known - best-of-3 formula assumed: " + _MAP_FORMULA[3]
        return f"{fmt} - " + (formula or "model-derived")[:120]
    b = str(basis or "").lower()
    if b:                                           # a plain-text basis: the format it names ('unknown' before 'bo3')
        if "unknown" in b:
            return "format not known - best-of-3 formula assumed: " + _MAP_FORMULA[3]
        if "bo1" in b or "best-of-1" in b:
            return "best-of-1: the map chance is the series chance"
        if "bo5" in b or "best-of-5" in b:
            return "best-of-5 formula: " + _MAP_FORMULA[5]
        if "bo3" in b or "best-of-3" in b:
            return "best-of-3 formula: " + _MAP_FORMULA[3]
        return str(basis)[:120]
    return ("best-of-3 formula applied to a best-of-1 match (an approximation)" if bo == 1 else
            "best-of-5 match read with the best-of-3 formula (an approximation)" if bo == 5 else
            "best-of-3 formula: " + _MAP_FORMULA[3])


def _map_basis_kind(basis, maps=None):
    """Where THIS grade's two map chances came from: 'derived' (both model-derived from the series price), 'source' (both
    from the selected source's own map markets) or 'partial' (one from its map market, the other derived). The grader's
    record decides when it has one (map_prob_basis.kind); else the odds' own map prices."""
    k = str((basis or {}).get("kind") or "").lower() if isinstance(basis, dict) else ""
    if k:
        if k.startswith("map winner prices"):
            return "source"
        if "the other model-derived" in k:
            return "partial"
        return "derived"
    maps = maps or {}
    n = sum(1 for x in ("map1", "map2") if maps.get(x))
    return "source" if n == 2 else "partial" if n == 1 else "derived"


def card_odds_info(res):
    """The card's odds lines (built from the full grade, before the recipe is stripped): source used, market + scope,
    why Thunderpick was not used, how odds act on this grade, the market-quality stake rule in this source's words,
    the retrieval time, the derived-maps note and the labels for the Match section / win-chance tile / footer."""
    od = res.get("odds") if isinstance(res.get("odds"), dict) else None
    g = res.get("grade") or {}
    if od is None or "p_more" not in g:
        return None
    pv = od.get("provenance") or {}
    src = odds_selected(od)
    perf = _is_perf(g)
    mq = g.get("market_quality")
    cap = _soft_cap()
    nm = res.get("next_match") or {}
    fb = str(pv.get("fallback_reason") or "").strip()
    fb = re.sub(r"https?://\S+", "", fb)[:160] or None
    out = {"source": src, "perf": perf, "market_quality": mq}
    if src == "thunderpick":
        label, market = "Thunderpick", pv.get("market") or "Match Winner"
        scope = pv.get("scope") or "series winner"
        out["scope_note"] = f"{market} - {scope}"      # owner 2026-10-16: no hedge wording (the basis stays in THUNDERPICK.md)
        out["price_note"] = "Bookmaker odds, margin removed proportionally"
        out["retrieved_at"] = pv.get("retrieved_at")
        out["time_note"] = "retrieved by us - the feed publishes no quote time"
        out["prices"] = {k: pv.get(k) for k in ("odds_team", "odds_opp", "implied_team_raw", "implied_opp_raw", "margin",
                                                  "p_team", "p_opp")}
    elif src == "oddspapi":
        book = od.get("book") or pv.get("book")
        label, market, scope = f"OddsPapi ({book})" if book else "OddsPapi", "match winner", "series winner"
        out["price_note"] = f"Bookmaker odds ({book})" if book else "Bookmaker odds"
    elif src == "polymarket":
        label, market, scope = "Polymarket", "moneyline market", "series winner"
        out["price_note"] = "Exchange price (bid/ask midpoint, or last trade when the spread is wide)"
    else:
        label = market = scope = None
    out["label"] = label
    if src:
        out["line"] = f"Odds source used: {label} ({market}, {scope})"
        out["fallback"] = None                          # owner 2026-10-16: no "not used / not usable" notes on the card
        out["match_label"] = f"Win chance ({label}{', margin removed' if src == 'thunderpick' else ''})"
        out["footer"] = f"{od.get('book')} via OddsPapi" if src == "oddspapi" and od.get("book") else label
    else:
        out["line"] = "Odds source used: none - no betting market found for this match"
        out["fallback"] = None
        out["match_label"] = "Win chance"
        out["footer"] = None
    adjusted = bool(perf and src and ((g.get("detail") or {}).get("market_effect") or {}).get("projection") is True)
    if adjusted:
        out["use"] = ("The match winner price adjusts the opponent effect in the kills projection. "
                      "The market-quality stake rule also applies.")
    elif perf:
        out["use"] = ("How odds are used here: stake rule only (market-quality cap) and context win chance - the "
                      "projection does not use odds")
    else:
        out["use"] = ("How odds are used here: the projection uses the win chance"
                      + ("" if src else " (no market: the older model grades the match as even)")
                      + "; the market-quality stake rule also applies")
    if mq == "SOFT":
        out["stake_rule"] = _soft_text("", src, od.get("book"), cap) if src in ("thunderpick", "oddspapi") else SOFT_TEXT_THIN
        out["stake_pill"] = (f"Bookmaker price · max {cap:g}U" if src in ("thunderpick", "oddspapi")
                             else f"Thin betting market · max {cap:g}U")
    elif mq in ("NONE", "NO MARKET"):
        out["stake_rule"] = "No betting market for this match - unit size limited"
        out["stake_pill"] = f"No betting market · max {cap:g}U"
    else:
        out["stake_rule"] = out["stake_pill"] = None
    if not src:
        out["match_note"] = ("No betting market found for this match - stake capped at "
                             f"{cap:g}U; {'the projection does not use odds' if perf else 'the older model grades the match as even'}")
        out["tile_note"] = "no market – stake capped" if perf else "no market – graded as even"
    else:
        out["match_note"] = None
        out["tile_note"] = (f"{label}{' (margin removed)' if src == 'thunderpick' else ''} · context"
                            f"{' + stake cap' if mq not in (None, 'HARD') else ''}; not in the projection"
                            if perf and not adjusted else f"{label} · in the projection")
    # the price ACTUALLY used - Thunderpick or a fallback - with our retrieval time and its age when graded, and whether
    # the selected odds changed this grade (2026-10-14 owner: a source label alone is not projection integration)
    if src:
        out["retrieved_at"] = out.get("retrieved_at") or pv.get("retrieved_at")
        out["quote_age_s"] = pv.get("quote_age_s")
        if src != "thunderpick" and not out.get("time_note"):
            out["time_note"] = f"our retrieval time of {label}'s prices"
    out["market_effect"] = (g.get("detail") or {}).get("market_effect")
    maps = od.get("maps") or {}
    mpb = (g.get("detail") or {}).get("map_prob_basis")
    kind = _map_basis_kind(mpb, maps)
    feeds = (" They feed the match simulation's map scenarios"
             + (" and the Maps 1–3 'map 3 played' chance - not the projection" if perf
                else " and the older model's projection") + ".")
    if src and kind != "source":
        basis = _map_basis_words(mpb, nm.get("bo"))
        how = basis if basis.startswith("best-of-1:") else f"{basis}; maps assumed equal and independent"
        if kind == "partial":                       # one map from the source's own market, the other derived
            have = "Map 1" if maps.get("map1") else "Map 2" if maps.get("map2") else "One map"
            out["maps_note"] = (f"{have} win chance from {label}'s own map market; the other map's chance is model-derived "
                                f"from the {label} series price ({how}).{feeds}")
        else:
            out["maps_note"] = (f"Map win chances are model-derived from the {label} series price ({how}) - {label} "
                                f"supplies no map prices.{feeds}")
    elif src:
        out["maps_note"] = f"Map win chances from {label}'s own map markets.{feeds}"
    else:
        out["maps_note"] = None
    return out


def odds_blip_note(res):
    """The card's notice for an odds blip (owner 2026-10-13: handled like an HLTV blip): the real condition - Thunderpick
    lists this match but has no current quote - and what the card's odds actually are, never presented as current
    Thunderpick odds."""
    g = res.get("grade") or {}
    why = _member_text(g.get("odds_transient_reason"))
    od = res.get("odds") if isinstance(res.get("odds"), dict) else {}
    src, book = odds_selected(od), od.get("book")
    fb = "Polymarket" if src == "polymarket" else (f"{book} via OddsPapi" if book else "OddsPapi") if src == "oddspapi" else None
    used = (f"this card's odds come from {fb} (the fallback source), not from Thunderpick" if fb else
            "the Thunderpick price on this card is not a current quote" if src == "thunderpick" else
            "this card has no betting-market odds")
    return f"Thunderpick lists this match but has no current quote{f' ({why})' if why else ''} - {used}."


def card_body(res):
    """The card's member JSON bytes: public(res), with the reason / note phrases that frozen model files write
    (pick_verdict.py, cs2_scout.py, grader.py) in neutral words - nw-1220, owner: no he / him / his on member pages. One pass
    over the encoded text (the phrases hold no JSON-escaped characters), so every field of the card is covered and the
    verdict / grade objects (logged by picklog) are never touched. Text only."""
    return grade_display.neutral_words(json.dumps(public(res), default=str)).encode()


def _public_flag(f, src=None, book=None):
    if f.startswith("SOFT BOOK"):                   # the market-quality cap, in the selected source's own words
        return _soft_text(f, src, book)
    if f.startswith("OLD PROJECTION") and "HLTV database not configured" in f:
        # the real cause (2026-10-13 audit: it read 'no HLTV data for this player or matchup')
        return HLTV_NOT_CONNECTED if hltv_required() else HLTV_NOT_CONFIGURED
    if f.startswith("RUST") or f.startswith("Note: last official map"):
        days = next((w for w in f.split() if w.isdigit()), None)
        return (f"Last official map {days} days ago" + (" - extra caution" if f.startswith("RUST") else "")) if days else None
    if f.startswith("TAPE:"):
        return "Projection differs from the last-10 average"
    if f.startswith("HLTV STALE: "):                # its text is written for members (cs2_scout._hltv_staleness)
        return f[len("HLTV STALE: "):]
    if ": no Maps 1-2 on this map" in f:
        return f.split(" - ")[0]
    for start, text in _FLAG_RULES:
        if f.startswith(start):
            if start == "FORM FIGHT" and units_all.enabled():
                return text[:-len(" - no units")]   # ua-1: the pick carries its letter's stake; the fact itself stays
            return text
    return None                                     # anything not listed stays private


def _hs_norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def series_hs(pb, prop):
    """Each last-10 series' headshots / kills on the maps the table shows (owner 2026-10-20: HS% on the card) - display
    only, never a grade input. The maps come from the same rows as the table: HLTV's series (the cached read the grade
    just made), else his BO3.gg maps; a series is filled only when the matched maps reproduce the table's own numbers
    (same date, opponent and per-map values) and every map has a real headshot count (0 with 12+ kills = missing)."""
    import cs2_scout
    stat = "headshots" if prop == "hs" else "kills"
    try:
        hl = cs2_scout._hltv_series(pb, 365)
    except Exception:
        hl = []
    pool = {}
    for m in list(hl or []) + list(pb.get("recent_maps") or []):
        pool.setdefault((str(m.get("date"))[:10], _hs_norm(m.get("opponent"))), []).append(m)
    for key in ("recent_form", "recent_form_map1", "recent_form_123"):
        rf = pb.get(key)
        for s in (rf or {}).get("series") or [] if isinstance(rf, dict) else []:
            n = len(s.get("values") or [])
            cands = {}
            for m in pool.get((str(s.get("date"))[:10], _hs_norm(s.get("opponent"))), []):
                cands.setdefault((m.get("source"), m.get("match_id")), []).append(m)
            for ms in cands.values():
                ms = sorted(ms, key=lambda m: m.get("number") or 9)[:n]
                if len(ms) != n or [m.get(stat) for m in ms] != list(s["values"]):
                    continue
                if any(m.get("headshots") is None or not m.get("kills") or (m["headshots"] == 0 and m["kills"] >= 12) for m in ms):
                    continue
                k, h = sum(m["kills"] for m in ms), sum(m["headshots"] for m in ms)
                s["hs"], s["hs_kills"], s["hs_pct"] = h, k, round(100 * h / k, 1)
                break


def protect_recipe(res):
    g = res.get("grade")
    sim0 = res.get("simulation")
    if isinstance(g, dict) and isinstance(sim0, dict) and sim0.get("anchored") and "rounds" not in sim0:
        try:                                        # display only (sim_rounds.py): the same runs grouped by map length,
            import sim_rounds                       # read from the full grade before its detail is trimmed below
            res["simulation"] = dict(sim0, rounds=sim_rounds.round_view(g))
        except Exception:
            traceback.print_exc()
    if isinstance(g, dict):
        g = res["grade"] = dict(g)                  # the member copy: the full grade object itself is left as it was
        flags = []
        src, book = odds_selected(res.get("odds")), (res.get("odds") or {}).get("book")
        for f in g.get("flags") or []:
            if ": no Maps 1-2 on this map" in f and _is_perf(g):
                continue                            # the performance model takes no map input: a stale note there
            t = _public_flag(f, src, book)
            if t and t not in flags:
                flags.append(t)
        g["flags"] = flags
        g["detail"] = {k: v for k, v in (g.get("detail") or {}).items() if k in KEEP_DETAIL}
        # dist / online_adj carry the spread (sd; HS: spread constant c, hs_per_kill) and the online weights (audit 58);
        # the chart uses dist_view, computed from the full grade before public()
        for k in ("lambda_base", "sd", "value", "market", "model_grade", "p_more_model", "h2h", "regional", "dist", "online_adj"):
            g.pop(k, None)
        if g.get("reason"):
            g["reason"] = next((t for k, t in _REASONS if g["reason"].startswith(k)), "Not graded")
    sim = res.get("simulation")
    if isinstance(sim, dict):
        res["simulation"] = {k: sim.get(k) for k in ("p_more", "p_push", "mean", "p10", "p50", "p90", "scenarios", "scenarios_note", "anchored", "rounds")}
    res.pop("simulation_error", None)
    o = (res.get("player_block") or {}).get("overall") or {}
    for k in ("kpr", "hs_pct", "form_blend", "kpr_single_window", "hs_single_window"):
        o.pop(k, None)                              # blended numbers + their weights stay private


def memory_mb():
    """Resident memory of this process (Linux/Railway); None elsewhere."""
    try:
        with open("/proc/self/status") as f:
            return round(int(next(l for l in f if l.startswith("VmRSS")).split()[1]) / 1024)
    except Exception:
        return None


_PAGE = {"mtime": None, "data": b""}
_WEBFILES = {}                                          # name -> {"mtime", "data"} for the other member pages
_FILE_LOCK = threading.Lock()


def page():
    """index.html from memory (re-read only when the file changes)."""
    f = WEB / "index.html"
    mt = f.stat().st_mtime
    if _PAGE["mtime"] != mt:
        with _FILE_LOCK:                                # single flight: 700 cold requests share ONE bytes object (follow-up
            if _PAGE["mtime"] != mt:                    # 2026-11-06: each racing read made its own copy, build and gzip)
                _PAGE["data"], _PAGE["mtime"] = f.read_bytes(), mt
    return build_stamp(_PAGE["data"])                   # the build id in its head (no commit set = the file's bytes)


_SPORTS_NAV_AFTER = (b'<a id="sportlol" href="/lol">LoL</a></nav>',                      # index.html header
                     b'<a href="/lol" class="on" aria-current="page">LoL</a></nav>')       # lol.html header
_SPORTS_NAV = b'<nav class="sportsw" aria-label="Sports"><a href="/sports">NFL / NBA</a></nav>'
_SPORTS_NAV_MEMO = {}                                   # id(page bytes) -> (page bytes, page with the link)


def sports_allow_id(user):
    """The allow-list id of a Whop user for SPORTS_UI=owner: "sa_" + sha256("scout-sports-allow|" + user)[:24]. A hash,
    so no Whop id is ever written to git or env; independent of SPORTS_TOKEN_SECRET (survives a rotation). The same
    formula is sports.gateway.allow_id (tested equal)."""
    import hashlib
    return "sa_" + hashlib.sha256(f"scout-sports-allow|{user}".encode("utf-8")).hexdigest()[:24]


def sports_nav(body):
    """The ONE Sports link on the esports pages, added only when SPORTS_UI is on (Handler._sports_on). Pure bytes edit
    after the game switcher - no sports import; with the flag off the page bytes are untouched
    (sports/tests/test_isolation_server.py). A page without the marker is returned unchanged.
    Memoised per page OBJECT: send_shared / encoded() cache the ETag + gzip by body identity, so a fresh copy per
    request would recompress the page every time (measured 2026-10-23: esports p95 5.6 s at 700 members without it)."""
    hit = _SPORTS_NAV_MEMO.get(id(body))
    if hit is not None and hit[0] is body:
        return hit[1]
    out = body
    for marker in _SPORTS_NAV_AFTER:
        if marker in body:
            out = body.replace(marker, marker + _SPORTS_NAV, 1)
            break
    if len(_SPORTS_NAV_MEMO) > 8:                        # two pages; old versions dropped when a file changes
        _SPORTS_NAV_MEMO.clear()
    _SPORTS_NAV_MEMO[id(body)] = (body, out)
    return out


# ---- new-version notice for open tabs (owner point 6, 2026-11-30). BUILD_ID is the deployed commit (the value /health reports as
# "commit", short form), read once: a deploy is a new process. Every response carries it as X-Scout-Build (Handler._write_response,
# headers only, so shared bodies, ETags and 304s are untouched) and each member page carries it in its head with web/scout-build.js
# inline (build_stamp, once per page OBJECT like sports_nav). The script compares the two on the answers the page already fetches
# and offers a refresh; nothing polls. No commit set (local runs, tests) or SCOUT_BUILD_NOTICE=0 = no header and every page byte for
# byte as before.
def read_build_id(environ=os.environ):
    """The short deployed commit, or "" when SCOUT_BUILD_NOTICE=0 (the rollback switch: no header, no notice, pages byte for byte)."""
    if str(environ.get("SCOUT_BUILD_NOTICE", "1")).strip().lower() in ("0", "off", "false", "no"):
        return ""
    return re.sub(r"[^0-9A-Za-z]", "", environ.get("RENDER_GIT_COMMIT", ""))[:12]


BUILD_ID = read_build_id()
_BUILD_MEMO = {}                                        # (id(page bytes), build, id(script bytes)) -> (page bytes, stamped page)


def build_stamp(body):
    """The member page `body` with <meta name="scout-build"> + web/scout-build.js inline before </head>. One bytes object per
    (page, build, script version): send_shared keys its ETag + gzip on body identity. A page without </head> goes out as it is."""
    build = BUILD_ID
    if not build or not isinstance(body, bytes):
        return body
    script = web_file("scout-build.js")
    key = (id(body), build, id(script))
    hit = _BUILD_MEMO.get(key)
    if hit is not None and hit[0] is body:
        return hit[1]
    with _FILE_LOCK:                                    # single flight (700 members on a cold page build it once)
        hit = _BUILD_MEMO.get(key)
        if hit is not None and hit[0] is body:
            return hit[1]
        i = body.rfind(b"</head>")
        out = body if i < 0 else (body[:i] + b'<meta name="scout-build" content="' + build.encode() + b'"><script>' + script
                                  + b"</script>" + body[i:])
        if len(_BUILD_MEMO) > 16:                       # a handful of pages; old versions drop when a file changes
            _BUILD_MEMO.clear()
        _BUILD_MEMO[key] = (body, out)
        return out


# Fixed artwork only. A user-supplied path is never opened as a file.
BOOK_LOGOS = {
    "/book-logos/v1/prizepicks": ("book-logos/prizepicks.png", "image/png"),
    "/book-logos/v1/underdog": ("book-logos/underdog.jpg", "image/jpeg"),
    "/book-logos/v1/sleeper": ("book-logos/sleeper.png", "image/png"),
    "/book-logos/v1/dabble": ("book-logos/dabble.jpg", "image/jpeg"),
    "/book-logos/v1/splash": ("book-logos/splash.png", "image/png"),
    "/book-logos/v1/epick": ("book-logos/epick.png", "image/png"),
    "/book-logos/v1/hotstreak": ("book-logos/hotstreak.png", "image/png"),
    "/book-logos/v1/draftkings": ("book-logos/draftkings.jpg", "image/jpeg"),
    "/book-logos/v1/unibet_au": ("book-logos/unibet_au.jpg", "image/jpeg"),
    "/book-logos/v1/fanduel": ("book-logos/fanduel.jpg", "image/jpeg"),
    "/book-logos/v1/betrivers": ("book-logos/betrivers.png", "image/png"),
    "/book-logos/v1/hardrockbet": ("book-logos/hardrockbet.jpg", "image/jpeg"),
    "/book-logos/v1/thunderpick": ("book-logos/thunderpick.jpg", "image/jpeg"),
    "/book-logos/v1/kalshi": ("book-logos/kalshi.jpg", "image/jpeg"),
    "/book-logos/v1/polymarket": ("book-logos/polymarket.png", "image/png"),
    "/book-logos/v1/bovada": ("book-logos/bovada.png", "image/png"),
    # Local labels for member-entered lines only. Does not register a price source.
    "/book-logos/v1/novig": ("book-logos/novig.jpg", "image/jpeg"),
    "/book-logos/v1/betmgm": ("book-logos/betmgm.jpg", "image/jpeg"),
    "/book-logos/v1/caesars": ("book-logos/caesars.jpg", "image/jpeg"),
    "/book-logos/v1/fanatics": ("book-logos/fanatics.jpg", "image/jpeg"),
    "/book-logos/v1/bet365": ("book-logos/bet365.jpg", "image/jpeg"),
    "/book-logos/v1/thescore": ("book-logos/thescore.jpg", "image/jpeg"),
}

SITE_ICONS = {"/favicon.ico": ("favicon.ico", "image/x-icon"), "/favicon-48.png": ("favicon-48.png", "image/png"),
              "/favicon-96.png": ("favicon-96.png", "image/png"), "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
              "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"),
              "/site.webmanifest": ("site.webmanifest", "application/manifest+json")}
# aasa-1220: the iPhone app's Associated Domains file (webcredentials for the sign-in callback; applinks only for a shared
# prop line "/" carrying all six keys). Static, public, identical on every host, never redirected (Apple's CDN needs a 200).
AASA_PATH = "/.well-known/apple-app-site-association"
# Whop's own file, unchanged (whop.com/.well-known/apple-platform-integrator/...): with it Apple allows Apple Pay in the form on /pay, and Whop
# shows Google Pay and PayPal there only after that. Whop's dashboard, Websites, says whether Apple found it.
APPLE_PAY_PATH = "/.well-known/apple-developer-merchantid-domain-association"


def _android_asset_links():
    """Public certificate fingerprints only. Play re-signs store builds with its own key."""
    fingerprints = [
        "66:BB:57:2B:97:B4:01:6D:BE:66:6A:83:CF:2A:14:2A:F1:F7:6E:50:8D:5A:73:F3:B0:B8:D6:5C:E0:A0:F6:14",  # Google Play
        "6C:B3:C8:48:39:9D:F3:44:DF:CE:F5:7C:D2:C8:FC:74:CB:AA:17:DD:BF:63:B3:B7:62:A4:37:C5:DE:44:93:8B",  # Local APK
    ]
    return [{"relation": ["delegate_permission/common.handle_all_urls"],
             "target": {"namespace": "android_app", "package_name": "com.propsgrader.android",
                        "sha256_cert_fingerprints": fingerprints}}]


def web_file(name):
    """A member page from memory (re-read only when the file changes) - lol.html was read from disk on every request."""
    f = WEB / name
    mt = f.stat().st_mtime
    c = _WEBFILES.get(name)
    if not c or c["mtime"] != mt:
        with _FILE_LOCK:                                # single flight, as page()
            c = _WEBFILES.get(name)
            if not c or c["mtime"] != mt:
                c = _WEBFILES[name] = {"mtime": mt, "data": f.read_bytes()}
    return c["data"]


_LANDING = {"raw": None, "url": None, "data": b""}
LANDING_PATHS = ("/", "/index.html", "/lol", "/sports", "/sports/")
OFFER_PATHS = ("/save50",)     # owner 2026-12-18: the win-back link. The landing for every visitor (signed in or not); its page script
#                               adds the owner's Whop code SAVE50 to the Monthly buttons. Same cached bytes as '/'; '/' stays the indexed page.
_LANDING_RV = {"body": None, "has": False}            # last summary body read -> has at least one published review


def landing_has_reviews():
    """True when the member-reviews summary already cached for /api/reviews/summary counts at least one published review, so the
    landing page reserves the carousel's height before the reviews arrive (2026-11-19: no layout shift under the headline).
    The SAME shared entry as that route: at most one SQLite read per 5 min per write, single flight, so 700 visitors at once
    cost one read. Reviews switched off -> False (their API answers 404, the carousel never fills). A failed read keeps the
    last answer - the landing page never fails over it."""
    try:
        if not reviews.page_on():
            return False
        _key, st, body = reviews.cached_summary(sys.modules[__name__])
        if body is not _LANDING_RV["body"]:
            _LANDING_RV.update(body=body, has=st == 200 and (json.loads(body).get("summary") or {}).get("count", 0) > 0)
    except Exception:
        pass
    return _LANDING_RV["has"]


def landing_page():
    """The signed-out landing page (web/landing.html) with the Join on Whop link filled in. ONE bytes object per (file
    version, join url, price, reviews yes/no): send_shared caches the ETag + gzip by body identity (see sports_nav). With at
    least one published review the <html> tag carries class="has-reviews" (the carousel's height is reserved at first paint)."""
    raw, url = web_file("landing.html"), landing_join_url()
    price, has_rv, pk = landing_price(), landing_has_reviews(), plans.cache_key()
    if (_LANDING["raw"] is not raw or _LANDING["url"] != url or _LANDING.get("price") != price or _LANDING.get("rv") != has_rv
            or _LANDING.get("plans") != pk):
        label = (" · " + htmllib.escape(price, quote=True)) if price else ""
        data = raw.replace(b"{{JOIN_URL}}", htmllib.escape(url, quote=True).encode("utf-8")).replace(b"{{PRICE_LABEL}}", label.encode("utf-8"))
        grid = plans.grid_html()          # owner 2026-11-30 "3 tops": Weekly, Monthly, Yearly (PLANS_SHOW / PLANS_HIDE applied)
        block = ('<div class="plans" id="plans"><h3 class="pk-h">Choose your plan</h3>' + grid +
                 '<p class="pk-f">Every plan includes the same Grader. Secure checkout on Whop.</p></div>') if grid else ""
        data = data.replace(b"{{PLAN_GRID}}", block.encode("utf-8"))
        if has_rv:
            data = data.replace(b'<html lang="en">', b'<html lang="en" class="has-reviews">', 1)
        _LANDING.update(raw=raw, url=url, price=price, rv=has_rv, plans=pk, data=data, next=None)
    return landing_next() if ui_next_default() else _LANDING["data"]


# Owner 2026-11-16: the landing page's Join buttons go straight to Whop checkout, not the member app page, so an ad click lands
# on the payment step. Owner 2026-11-30 ("7 subscription plans are not needed 3 tops"): the site offers Weekly, Monthly and Yearly
# only and no free trial anywhere, so every landing Join button opens the Monthly checkout (plans.join_url). Existing trial members
# keep access (whop_auth's rule is unchanged). Member paywall links keep whop_auth.upgrade_url().
# Every plan id, price and checkout lives in plans.py (verified from Whop's checkout pages Nov 30); these names stay as read-only
# aliases of the registry defaults (LANDING_TRIAL_URL is no button's link any more).
LANDING_TRIAL_URL = plans.default_checkout(plans.get("trial"))         # registry default only: not offered (owner 2026-11-30)
LANDING_MONTHLY_URL = plans.default_checkout(plans.get("monthly"))     # $24.99/month
LANDING_WEEKLY_URL = plans.default_checkout(plans.get("weekly"))       # $9.99/week
LANDING_CHECKOUT_URL = LANDING_MONTHLY_URL


def landing_join_url():
    """The flag-off landing (web/landing.html)'s Join buttons: Monthly (plans.button_url: our pay page, or Whop). LANDING_JOIN_URL overrides it
    without a deploy only with a whop.com link to an offered plan (plans.offered_link: Weekly, Monthly or Yearly by default); a link
    to the trial, 3 months, 6 months, Lifetime or anything else is ignored (owner 2026-11-30 "3 tops"; review 2026-11-30)."""
    return plans.offered_link((os.environ.get("LANDING_JOIN_URL") or "").strip()) or plans.button_url(plans.FEATURED)


def _whop_url(name, default):
    v = (os.environ.get(name) or "").strip()
    return v if v.startswith("https://whop.com/") else default


def landing_monthly_url():
    """The v3 landing's Join buttons: Monthly, on our pay page (plans.button_url; SCOUT_PAY_LINKS=0 = Whop's checkout). LANDING_MONTHLY_URL (a
    whop.com link) overrides it without a deploy. The free trial is offered nowhere (owner 2026-11-30); LANDING_TRIAL_URL drives no button."""
    return plans.button_url(plans.FEATURED)


def landing_weekly_url():
    """The Weekly plan's button, as landing_monthly_url. LANDING_WEEKLY_URL (a whop.com link) overrides it without a deploy."""
    return plans.button_url("weekly")


_PLAN_CHECK = {"at": None, "result": None}
_PLAN_CHECK_LOCK = threading.Lock()
PLAN_CHECK_TIMEOUT = 8


def plans_admin(check=False):
    """/admin/plans.json: the registry (plans.admin_view) plus the last Whop comparison. check=True runs one comparison now: GET
    https://api.whop.com/api/v1/plans/<id> per plan with the WHOP_API_KEY bearer, PLAN_CHECK_TIMEOUT s each, no retry, one check at
    a time (a second caller gets 'busy'). A non-200 or a missing field is 'unreadable', never a mismatch. The key is never echoed."""
    out = {"verified_on": plans.VERIFIED_ON, "product": plans.PRODUCT, "hidden": sorted(plans.hidden()),
           "plans": plans.admin_view(), "api_key_set": bool(os.environ.get("WHOP_API_KEY"))}
    if check:
        if not os.environ.get("WHOP_API_KEY"):
            out["check"] = {"error": "WHOP_API_KEY not set"}
            return out
        if not _PLAN_CHECK_LOCK.acquire(blocking=False):
            out["check"] = {"error": "busy: a check is already running"}
            return out
        try:
            import requests as _rq
            hdr = {"Authorization": f"Bearer {os.environ.get('WHOP_API_KEY', '')}"}
            res = {}
            for p in plans.PLANS:
                try:
                    r = _rq.get("https://api.whop.com/api/v1/plans/" + p.plan_id, headers=hdr, timeout=PLAN_CHECK_TIMEOUT)
                    if r.status_code != 200:
                        res[p.key] = {"status": "unreadable", "http": r.status_code}
                        continue
                    st, det = plans.compare(p, r.json())
                    res[p.key] = {"status": st, **({"details": det} if det else {})}
                except Exception as e:
                    res[p.key] = {"status": "unreadable", "error": type(e).__name__}
            _PLAN_CHECK.update(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), result=res)
        finally:
            _PLAN_CHECK_LOCK.release()
    out["last_check"] = {"at": _PLAN_CHECK["at"], "plans": _PLAN_CHECK["result"]} if _PLAN_CHECK["at"] else None
    return out


def landing_price():
    """LANDING_PRICE (e.g. "$24.99/month"): the price shown on the landing page's Join buttons, read per request so the owner sets
    or changes it in Render without a deploy. Unset -> no price shown (never a guessed number). Plain text, 40 chars max."""
    v = (os.environ.get("LANDING_PRICE") or "").strip()
    return v[:40] if v else ""


# The landing page's product screenshots (web/landing/*.webp, real board / player card / books table). Public, fixed names,
# immutable per deploy: a long public cache so Cloudflare serves the ad traffic, not the container.
LANDING_IMAGES = {"/landing/board.webp", "/landing/card.webp", "/landing/odds.webp", "/landing/slips.webp", "/landing/slip.webp", "/landing/realslip-scout.webp", "/landing/realslip-pp.webp",
                  # the upgraded landing's three-device hero (2026-12-01): real member screens, saved read-only that day
                  "/landing/pro-laptop.webp", "/landing/pro-tablet.webp", "/landing/pro-phone.webp",
                  # the multi-sport landing's device group (2026-12-10): the NBA board and one NBA card, real member screens
                  "/landing/multi-laptop.webp", "/landing/multi-tablet.webp",
                  # its phone plays a tour of the member app (2026-12-11): real screens cut into strips (bars, three boards, one card and its tabs)
                  *(f"/landing/multi-tour-{k}.webp" for k in ("bar", "nav", "nba", "nfl", "cs2", "card", "tabs", "card-results", "card-minutes", "card-lines", "card-stats")),
                  # the second pass (2026-12-12, landing_multi2.py): the same set from the member app as it is that day
                  "/landing/multi2-laptop.webp", "/landing/multi2-tablet.webp",
                  *(f"/landing/multi2-tour-{k}.webp" for k in ("bar", "nav", "nba", "nfl", "cs2", "card", "tabs", "card-results", "card-minutes", "card-lines", "card-stats")),
                  # the third pass (2026-12-17, landing_multi3.py): the member app's current look
                  *(f"/landing/multi3-{k}.webp" for k in ("laptop", "tablet", "bar", "nav", "nav2", "board", "card", "h2h", "build"))}


LANDING_NEXT_FONTS = (b'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=IBM+Plex+Mono:wght@400;500'
                      b'&family=IBM+Plex+Sans:wght@400;500;600&display=swap">')


_PUBLIC_NEXT = {}                                       # id(page bytes) -> (page bytes, restyled copy)


def public_next(body):
    """UI_NEXT: a small signed-out page (the public record) with web/public-next.css added after its own styles. Styling only:
    the same markup, script and data. One bytes object per page version (send_shared keys its ETag + gzip on body identity)."""
    hit = _PUBLIC_NEXT.get(id(body))
    if hit is not None and hit[0] is body:
        return hit[1]
    i = body.rfind(b"</head>")
    out = body if i < 0 else body[:i] + LANDING_NEXT_FONTS + b"<style>" + web_file("public-next.css") + b"</style>" + body[i:]
    if len(_PUBLIC_NEXT) > 8:
        _PUBLIC_NEXT.clear()
    _PUBLIC_NEXT[id(body)] = (body, out)
    return out


def landing_next():
    """UI_NEXT: the signed-out page in the redesign's identity. The same landing.html with web/landing-next.css added after its own
    styles; one bytes object per landing version (send_shared keys its ETag + gzip on body identity)."""
    if _LANDING.get("next") is None:
        base = _LANDING["data"]
        i = base.rfind(b"</head>")
        _LANDING["next"] = base if i < 0 else base[:i] + LANDING_NEXT_FONTS + b"<style>" + web_file("landing-next.css") + b"</style>" + base[i:]
    return _LANDING["next"]


def landing_v3_page():
    """v3 on: the signed-out page built by landing_v3 (web/v3/landing-story.html, real board / review data from the shared caches,
    one bytes object per build). Any failure there serves the last good v3 page that landing_v3 built (the same bytes object, so
    its ETag and gzip are reused); with none yet, the classic page (web/landing.html + the v3 overlay)."""
    try:
        import landing_v3
        return landing_v3.page(sys.modules[__name__], landing_monthly_url())
    except Exception:
        try:
            import landing_v3
            last = landing_v3._STATE.get("page")
            if isinstance(last, bytes) and last:
                return last
        except Exception:
            pass
        landing_page()
        return ui_v3.page(_LANDING["data"], "landing")


def landing_route(path):
    """Paths whose signed-out visitor gets the landing page: the CS2 page always, /lol only when it is released
    (otherwise unchanged), /sports only when SPORTS_UI is set at all (otherwise the unknown-route answer, unchanged)."""
    if path in ("/", "/index.html"):
        return True
    if path == "/lol":
        return lol_public()
    if path in ("/sports", "/sports/"):
        return os.environ.get("SPORTS_UI", "").strip().lower() in ("1", "true", "yes", "on", "owner")
    return False


# Research workspace preview, gated by Handler._workspace_on. Fixed names only - web_file has no path guard, so a request
# path never reaches it. Its API lives in workspace_api.py, imported on the first allowed request: it reads saved grades
# and offers and never grades, logs a forecast or changes a stake.
WORKSPACE_ROUTES = {"/preview/workspace": ("workspace.html", "text/html; charset=utf-8"),
                    "/preview/workspace/workspace.css": ("workspace.css", "text/css; charset=utf-8"),
                    "/preview/workspace/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
                    "/preview/workspace/workspace-data.js": ("workspace-data.js", "text/javascript; charset=utf-8")}
WORKSPACE_API = "/preview/workspace/api/"

# Upgraded member pages, gated by Handler._upgrade_on (SCOUT_UPGRADE, default off). The pages stay at their own routes and the
# files on disk are never edited: the gate adds one stylesheet and one script to the bytes it sends. Off, nothing below runs and
# the page bytes are the file's (tests/test_upgrade_gate.py). The API is the workspace's, on its own prefix and its own gate.
UPGRADE_ROUTES = {"/upgrade/upgrade.css": ("upgrade.css", "text/css; charset=utf-8"),
                  "/upgrade/hub.js": ("upgrade-hub.js", "text/javascript; charset=utf-8"),
                  "/upgrade/cards.js": ("upgrade-cards.js", "text/javascript; charset=utf-8"),   # the hub card's restored panels + odds
                  "/upgrade/hub.css": ("upgrade-hub.css", "text/css; charset=utf-8"),
                  "/upgrade/hub-plus.css": ("upgrade-hub-plus.css", "text/css; charset=utf-8"),   # the previous design's card + row additions
                  "/upgrade/upgrade.js": ("upgrade.js", "text/javascript; charset=utf-8"),
                  # UI_NEXT (the redesign, 2026-11-11): its own two sheets. hub.css is not loaded with it, and nothing asks for
                  # these unless the page's head script chose the new design (UI_NEXT=1, or the member's /preview/next cookie)
                  "/upgrade/lines.js": ("upgrade-lines.js", "text/javascript; charset=utf-8"),   # board rows by prop (pure grouping)
                  "/upgrade/next-base.css": ("upgrade-next-base.css", "text/css; charset=utf-8"),
                  "/upgrade/next.css": ("upgrade-next.css", "text/css; charset=utf-8")}
UPGRADE_API = "/api/upgrade/"
UI_NEXT_PREVIEW = "/preview/next"                       # member-gated like the board: turns the redesign on for this browser only
UI_PREV_PATH = "/preview/current"                       # member-gated: this browser goes back to the design before the redesign
UI_NEXT_COOKIE = "scout_design"                         # next = the redesign, current = the design before it; read by the page's head script.
                                                        # Renamed from scout_ui on 2026-11-13 (previous design back): an old scout_ui=next
                                                        # cookie from the redesign preview no longer keeps a browser on the redesign


def ui_next_default():
    """The design before the 2026-11-11 redesign is the default again (owner 2026-11-13: "bring previous ui back but keep the cards with
    this exact amount of data"): its look, board, toolbar, navigation and fonts, with the redesign's full player card inside it
    (web/upgrade-hub-plus.css). UI_NEXT=1 puts every member on the redesign in one step: the flag is read on each request, so a Render
    env change applies without a deploy. A member's own choice (/preview/current, /preview/next) still wins over the default either way."""
    return os.environ.get("UI_NEXT", "").strip().lower() in ("1", "true", "on", "yes")
_UPGRADE_MEMO = {}                                      # (id(page bytes), name, tokens) -> (page bytes, upgraded page)
POTD_ROUTE = "/upgrade/potd.js"                         # potd-1 (SCOUT_POTD): the Pick of the Day view's script; off = unknown route
_POTD_MEMO = {}                                         # id(upgraded page) -> (upgraded page, page with the POTD script)
_POTD_TAG = b'<script src="/upgrade/potd.js" defer></script>'


def potd_on():
    return os.environ.get("SCOUT_POTD", "").strip() == "1"


def potd_page(key, body):
    """potd-1: (key, body) of an upgraded member page with the Pick of the Day script added before </body>, under its own cache key.
    SCOUT_POTD off = (key, body) exactly as given (same bytes, same key). Memoised per page OBJECT with a single flight, as
    upgrade_page is (send_shared keys its ETag + gzip by body identity)."""
    if not potd_on() or not isinstance(body, bytes):
        return key, body
    k2 = None if key is None else tuple(key) + ("potd",)
    hit = _POTD_MEMO.get(id(body))
    if hit is not None and hit[0] is body:
        return k2, hit[1]
    with _UPGRADE_LOCK:
        hit = _POTD_MEMO.get(id(body))
        if hit is not None and hit[0] is body:
            return k2, hit[1]
        j = body.rfind(b"</body>")
        out = body[:j] + _POTD_TAG + body[j:] if j >= 0 else body
        if len(_POTD_MEMO) > 24:
            _POTD_MEMO.clear()
        _POTD_MEMO[id(body)] = (body, out)
        return k2, out


REVIEW_ASK_ROUTE = "/upgrade/review-ask.js"             # ra-1210 (SCOUT_REVIEW_ASK): the member review request card; off = unknown route
_ASK_MEMO = {}                                          # id(page) -> (page, page with the review-ask script)
_ASK_TAG = b'<script src="/upgrade/review-ask.js" defer></script>'


def review_ask_on():
    return os.environ.get("SCOUT_REVIEW_ASK", "").strip() == "1"


def review_ask_page(key, body):
    """ra-1210: (key, body) of an upgraded member page with the review-ask script added before </body>, under its own cache key.
    SCOUT_REVIEW_ASK off = (key, body) exactly as given (same bytes, same key). Memoised per page OBJECT with a single flight, as
    potd_page is (send_shared keys its ETag + gzip by body identity)."""
    if not review_ask_on() or not isinstance(body, bytes):
        return key, body
    k2 = None if key is None else tuple(key) + ("review_ask",)
    hit = _ASK_MEMO.get(id(body))
    if hit is not None and hit[0] is body:
        return k2, hit[1]
    with _UPGRADE_LOCK:
        hit = _ASK_MEMO.get(id(body))
        if hit is not None and hit[0] is body:
            return k2, hit[1]
        j = body.rfind(b"</body>")
        out = body[:j] + _ASK_TAG + body[j:] if j >= 0 else body
        if len(_ASK_MEMO) > 24:
            _ASK_MEMO.clear()
        _ASK_MEMO[id(body)] = (body, out)
        return k2, out


def member_page(key, body):
    """The upgraded member page's optional scripts (each off = the bytes as given): the Pick of the Day, then the review request."""
    return review_ask_page(*potd_page(key, body))
_UPGRADE_LOCK = threading.Lock()
UI_TOKENS_ROUTE = "/upgrade/tokens.css"                 # SCOUT_UI_TOKENS=1 only; off = the unknown-route answer
PICKEM_EV_ROUTE = "/upgrade/ev.js"                      # SCOUT_PICKEM_EV=1 only (the +EV board's page script); off = unknown route


def ui_tokens_on():
    """SCOUT_UI_TOKENS (default off): the hub on the classic 1Time tokens via its own stylesheet. Off, upgrade_page and hub.css are
    byte for byte what they were."""
    return os.environ.get("SCOUT_UI_TOKENS", "").strip() == "1"


def classic_lazy_on():
    """audit 2026-11-05: on the upgraded CS2 page the classic page is built only when it is shown (?view=classic, a classic route such
    as #matches, or the research board unavailable). Until then it waits in a <template>: not in the page, not read by screen readers,
    its scripts not run. SCOUT_CLASSIC_LAZY=0 sends it built at once, as before."""
    return os.environ.get("SCOUT_CLASSIC_LAZY", "").strip() != "0"


# Builds the template's classic page in place: scripts are recreated so they run, in page order, once every node is in. The research
# board's routes keep it unbuilt; upgrade.js / hub.js call scoutClassicMount() when the board is not shown after all. The classic
# sign-in lock (body.locked, lifted by the classic script) waits with it, so its rules never hide the board's own header.
CLASSIC_MOUNT = br"""<script>(function(){
var t=document.getElementById('scout-classic');
window.scoutClassicMount=function(){
if(!t||!t.parentNode)return false;
var b=document.body;if(b.dataset.classicLocked){b.classList.add('locked');delete b.dataset.classicLocked;}
var f=document.importNode(t.content,true),list=f.querySelectorAll('script');
for(var i=0;i<list.length;i++){var o=list[i],n=document.createElement('script');for(var a=0;a<o.attributes.length;a++)n.setAttribute(o.attributes[a].name,o.attributes[a].value);n.text=o.text;o.parentNode.replaceChild(n,o);}
var p=t.parentNode;p.insertBefore(f,t);p.removeChild(t);t=null;
document.dispatchEvent(new Event('scout-classic-mount'));
return true;};
var h=location.hash;
if(window.scoutClassic||!(!h||h==='#all-sports'||/^#(?:board(?:\/|$)|scout\/|\/(?:board|games|slips|results|record|tools|picks|alerts|books|ev|arb)(?:[?\/]|$))/.test(h)))window.scoutClassicMount();
else if(document.body.classList.contains('locked')){document.body.classList.remove('locked');document.body.dataset.classicLocked='1';}
})();</script>"""


# speed-1217 (SCOUT_FAST_PAGES): the member page asks for its sign-in answer, its first board and its scripts while the page itself is
# still arriving, instead of one after the other (page, upgrade.js, /me, hub.js, board: five round trips on a phone). upgrade.js takes
# each early answer once (scoutEarly); one that failed, stopped (15 s; a board, which shares the line with the scripts, 30 s) or is
# older than that is simply asked for again. Each is stamped when it lands (scoutAt): the page sets its clock by the answer's Date, and
# an answer that waited for the scripts must not set it back (prices would look newer). The board here is the one the address opens;
# the server's own gates answer it exactly as a later read. Never with ?token= (the owner's link sends a header).
# Only the v3 page can use board-first and the portrait index. Cancel their unused error bodies even if the scripts never take them.
_FAST_OLD = br"""<link rel="modulepreload" href="/upgrade/hub.js"><script>(function(){
window.scoutFast=true;
if(!document.documentElement.classList.contains('scout-boot'))return;
var q=new URLSearchParams(location.search),h=location.hash,e={};if(q.has('token'))return;
var v3=document.documentElement.hasAttribute('data-ui-v3'),discard=function(r){if(r.body)r.body.cancel().catch(function(){});};
var ask=function(p,low,preview){var c=new AbortController(),o={credentials:'same-origin',cache:'no-store',signal:c.signal},ms=low?30000:15000;if(low)o.priority='low';setTimeout(function(){c.abort();},ms);e[p]={end:Date.now()+ms,r:fetch('/api/upgrade/'+p,o).then(function(r){r.scoutAt=Date.now();if(preview&&!r.ok)discard(r);return r;}).catch(function(){return null;})};};
ask('me');
var m=/^#(?:\/|scout\/)board(?:\?(.*))?$/.exec(h),s=null;
if(!q.has('player'))s=m?new URLSearchParams(m[1]||'').get('sport'):!h||/^#board(?:\/(?:all|prizepicks|underdog))?$/.test(h)?(location.pathname==='/'?'cs2':location.pathname==='/lol'?'lol':null):null;
if(s&&s!=='all'&&/^[a-z0-9]{2,12}$/.test(s)){ask(s==='cs2'?'board':'board?sport='+s,1);if(v3){window.scoutEarlyImg=window.scoutEarlyImg||{};window.scoutEarlyImg[s]=fetch('/img/index/'+s+'.json',{credentials:'same-origin',priority:'low'}).then(function(r){if(r.ok)return r.json();discard(r);return null;}).catch(function(){return null;});}}
window.scoutEarly=function(p){var x=e[p];delete e[p];return x&&Date.now()<x.end?x.r:null;};
})();</script>"""

# board-instant 1222. scoutFlags tells the page's scripts which of its switches are on. With SCOUT_BOARD_FIRST the small first page of the
# board (/api/upgrade/board-first, board_first.py) is asked for right after the sign-in answer, the whole board after it at low priority;
# "#/board" with no sport (and the first run's ?welcome=1) opens All, whose first page comes from the sports' packs in one answer.
_FAST_ASKS = _FAST_OLD[_FAST_OLD.index(b"var m=/^#"):_FAST_OLD.index(b"window.scoutEarly=")]
_FAST_IMG = _FAST_ASKS[_FAST_ASKS.index(b"if(v3){"):_FAST_ASKS.rindex(b"}")]      # the picture list, asked for beside the board
_FIRST_ASKS = br"""var m=/^#(?:\/|scout\/)board(?:\?(.*))?$/.exec(h),s=null,b;
if(!q.has('player')){if(m){b=new URLSearchParams(m[1]||'');s=b.get('welcome')==='1'?'all':b.get('sport')||'all';}
else if(!h||/^#board(?:\/(?:all|prizepicks|underdog))?$/.test(h))s=location.pathname==='/'?'cs2':location.pathname==='/lol'?'lol':null;}
if(s&&/^[a-z0-9]{2,12}$/.test(s)){if(v3)ask('board-first?sport='+s,0,1);if(s!=='all'){ask(s==='cs2'?'board':'board?sport='+s,1);""" + _FAST_IMG + b"""}}
"""


def _switch(name):
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def head_first_on():
    """SCOUT_HEAD_FIRST (default on): the loading veil and the early asks sit before every style sheet, so they do not wait for one.
    "0" = at the end of the head, as before. The sheets keep their places and order either way."""
    return _switch("SCOUT_HEAD_FIRST")


def page_flags():
    """(first page of the board, its pictures, the other sports when idle): SCOUT_BOARD_FIRST, SCOUT_FACES_FIRST, SCOUT_SPORTS_IDLE."""
    return tuple(_switch(k) for k in ("SCOUT_BOARD_FIRST", "SCOUT_FACES_FIRST", "SCOUT_SPORTS_IDLE"))


def fast_head(flags):
    flags = tuple(int(bool(x)) for x in flags)
    out = _FAST_OLD.replace(b"window.scoutFast=true;\n", b"window.scoutFast=true;\nwindow.scoutFlags={first:%d,faces:%d,idle:%d};\n" % flags, 1)
    return out.replace(_FAST_ASKS, _FIRST_ASKS, 1) if flags[0] else out


FAST_HEAD = fast_head((1, 1, 1))


# my-sports-1223 (ui_v3.my_sports_on): the page opened plainly ("/" or "/#/board") goes to the member's own first sport before anything reads the
# address, so its board is the first one asked for and nothing on screen moves. Back within half an hour: the sport they were reading. The
# device's copy (web/upgrade-hub.js H.my) says which; an address that names a sport, a prop, a tab or a view keeps its own.
MY_SPORTS_HEAD = br"""<script>(function(){
if(location.pathname!=='/'||location.search||!/^(?:#\/board)?$/.test(location.hash)||!document.documentElement.classList.contains('scout-boot'))return;
window.scoutPlainOpen=true;
try{var p=JSON.parse(localStorage.getItem('scout-my-sports')||'null'),v=p&&p.v,ago=p&&Date.now()-p.t,s=v&&v.length?(p.last&&ago>=0&&ago<1800000?p.last:v[0]):'';
if(!/^[a-z0-9]{2,12}$/.test(s))return;
history.replaceState(history.state,'','#/board?sport='+s);window.scoutOpenSport=s;}catch(e){}
})();</script>"""


# tools-new-1224 (ui_v3.tools_new_on): the old addresses of the tools that moved into the board's page open them there. Each kind of old page
# has its own line: which hash goes where.
TOOLS_NEW_HEAD = {"sports": br"""<script>(function(){
if(!document.documentElement.hasAttribute('data-ui-v3'))return;
function go(){var m=/^#\/(sheets|compare|player)(?:\/([^?]*))?(?:\?(.*))?$/.exec(location.hash);if(!m||(m[1]==='player'&&!m[2]))return;
location.replace('/#/tools?v3='+m[1]+(m[2]?(m[1]==='player'?'&id=':'&sheet=')+m[2]:'')+(m[3]?'&'+m[3]:''));}
go();window.addEventListener('hashchange',go);
})();</script>""",
                  "cs2": br"""<script>(function(){
if(!document.documentElement.hasAttribute('data-ui-v3'))return;
function go(){var h=location.hash,q=new URLSearchParams(location.search),m=/^#(one|slate|matches)(?:\/([a-z]+))?$/.exec(h),n='';
if(q.has('slip')||!m&&(!q.has('p')||/^#\//.test(h)||q.get('bv')==='1'))return;
m=m||[h,'one'];
q.delete('view');
if(m[1]==='one')n=q+''&&'&'+q;else if(m[2])n='&bk='+m[2];
location.replace('/#/tools?v3='+m[1].replace('one','grader')+n);}
go();window.addEventListener('hashchange',go);
})();</script>"""}


def classic_board_on():
    """Owner, Dec 24 2026: "get rid of the classic board on the site we don't need it anymore", "site and app". Off (default) = no link to it
    anywhere, its old addresses open the board, and a board that cannot start says so and offers another try. The tools that live on the
    same old pages stay: Single prop grader, Match research, Slate, NBA / NFL Sheets, Compare and player pages, shared slips.
    SCOUT_CLASSIC_BOARD=1 = the old board back, with its links."""
    return os.environ.get("SCOUT_CLASSIC_BOARD", "").strip() == "1"


def record_page_on():
    """Owner, Dec 24 2026: "Get rid of public record no-longer needed". Off (default) = no Public Record page, menu entry, letter link or share
    line on the site or in the app; its old addresses open My picks (members) or the front page. The settled results stay stored and the
    admin reports read them as before. SCOUT_RECORD_PAGE=1 = the pages back."""
    return os.environ.get("SCOUT_RECORD_PAGE", "").strip() == "1"


# In front of NO_CLASSIC_HEAD, which would send "#results" to the record: the address changes before the page or its loading screen reads it.
NO_RECORD_HEAD = br"""<script>(function(){
var r=document.documentElement;r.setAttribute('data-no-record','1');
function go(){if(/^#(?:results|\/(?:results|record)|scout\/(?:results|record))(?:[?\/]|$)/.test(location.hash))history.replaceState(history.state,'','/#/picks');}
go();window.addEventListener('hashchange',go);window.addEventListener('popstate',go);
})();</script>"""


# launch-1225, mark "app": an address the board's page has no page for (web/upgrade-hub.js route() knows the same names).
_LOST_JS = br"""function lost(h){return h.length>1&&(P==='lol'&&/^#board/.test(h)||!/^#(?:all-sports$|\/?slips(?:\?|$)|board(?:\/(?:all|prizepicks|underdog))?$|scout\/(?:board|games|studio|picks|record|alerts|tools|books|ev|arb)(?:\?|$)|\/(?:board|games|results|record|tools|picks|alerts|books|ev|arb)(?:\?|$))/.test(h));}"""
# Before the loading screen reads the address: a wrong or old one is the board's from the start, so it loads as the board does (the loading
# screen, then the board). "All" by name: a plain "#/board" is the member's own first sport or, in the installed app, the last place. The old
# tools' and boards' names stay for NO_CLASSIC_HEAD and TOOLS_NEW_HEAD.
LOST_HEAD = br"""<script>(function(){
var r=document.documentElement,P=r.getAttribute('data-upgrade'),L=location,q=new URLSearchParams(L.search),h=L.hash;
""" + _LOST_JS + br"""
if(!r.hasAttribute('data-ui-v3')||P!=='cs2'&&P!=='lol'||!lost(h))return;
if(q.has('slip')||q.has('p')||q.has('player')||q.get('view')==='classic'||q.get('bv')==='1'||P==='cs2'&&/^#(?:one|matches|slate|results|moneylines|board)\b/.test(h))return;
if(P==='lol')L.replace('/#/board?sport=lol');else history.replaceState(history.state,'','#/board?sport='+(/^#(?:\/|scout\/)/.test(h)?'all':'cs2'));
})();</script>"""

# First in the head, before the page asks for anything. Plain ES5: it must run wherever the page does.
NO_CLASSIC_HEAD = br"""<script>(function(){
var r=document.documentElement,P=r.getAttribute('data-upgrade'),L=location;
r.setAttribute('data-no-classic','1');
function where(asked){                                    // the address that replaces an old board's address, or '' = this page stays
var q=new URLSearchParams(L.search),h=L.hash,lg,m;
if(P==='cs2'){
if(q.has('slip')||(q.has('p')&&q.get('bv')!=='1')||/^#(?:one|matches|slate)(?:\/|$)/.test(h))return '';
if(!asked&&q.get('view')!=='classic'&&q.get('bv')!=='1'&&!/^#(?:results|moneylines|board\/moneylines)/.test(h))return '';
if(/^#(?:board\/)?moneylines/.test(h))return '/#/tools?v3=moneylines';
if(/^#slips/.test(h))return '/#/slips';
if(/^#results/.test(h))return '/#/results';
return '/#/board?sport=cs2';}
if(!asked&&q.get('view')!=='classic')return '';
if(P==='lol')return '/#/board?sport=lol';
if(P==='sports'){
if(h&&!/^#\/?(?:board(?:[?\/]|$)|$)/.test(h))return '';
m=/[?&](?:lg|sport)=([a-z0-9]+)/.exec(h);lg=m?m[1]:'nba';
return '/#/board?sport='+lg;}
return '';}
function go(asked){var to=where(asked);if(to){L.replace(to);return true;}return false;}
if(go(false))return;
window.addEventListener('hashchange',function(){go(false);});
document.addEventListener('click',function(e){
if(e.button||e.ctrlKey||e.metaKey||e.shiftKey||!e.target.closest)return;
var b=e.target.closest('#mode button[data-v="board"],#mode button[data-v="slips"],a[href^="#/board"],a[href="#board"]');
if(!b||document.querySelector('#u-hub:not([hidden])'))return;
if(b.tagName==='A'&&P!=='sports'&&b.getAttribute('href')!=='#board')return;
e.preventDefault();e.stopPropagation();
var m=/[?&]lg=([a-z0-9]+)/.exec(b.getAttribute('href')||'')||/[?&]lg=([a-z0-9]+)/.exec(L.hash);
L.assign(b.getAttribute('data-v')==='slips'?'/#/slips':'/#/board?sport='+(P==='sports'?(m?m[1]:'nba'):P));
},true);
""" + _LOST_JS + br"""
var show=null;                                            // the page a failed start used to uncover
window.scoutNoBoard=function(){
var old=document.getElementById('u-boot-note');if(old||document.getElementById('u-no-board')||!document.body)return;
var light=r.getAttribute('data-theme')==='light',b=document.createElement('div');
b.id='u-no-board';b.setAttribute('role','alert');
b.style.cssText='position:fixed;inset:0;z-index:2147483600;visibility:visible;display:grid;place-content:center;justify-items:center;gap:16px;padding:24px;text-align:center;font:500 16px/1.45 Inter,system-ui,sans-serif;'+(light?'background:#f6f7f9;color:#0e1320':'background:#0b0f17;color:#e8edf4');
b.innerHTML='<p style="margin:0;max-width:320px">The board did not load.</p><button type="button" style="min-height:44px;padding:0 22px;border:0;border-radius:12px;font:600 15px/1 Inter,system-ui,sans-serif;cursor:pointer;'+(light?'background:#0e1320;color:#fff':'background:#fff;color:#0e1320')+'">Try again</button>';
b.querySelector('button').onclick=function(){L.reload();};
document.body.appendChild(b);
if(app())var t=setInterval(function(){if(!b.parentNode||stands()){clearInterval(t);b.remove();}},100);};   // a page came up after all
function app(){return (' '+(r.getAttribute('data-launch')||'')+' ').indexOf(' app ')>=0;}
function stands(){return !!document.querySelector('#u-hub:not([hidden])');}
Object.defineProperty(window,'scoutClassicMount',{configurable:true,get:function(){return function(){
var h=L.hash,q=new URLSearchParams(L.search);
if(P==='cs2'?(q.has('slip')||q.has('p')||/^#(?:one|matches|slate)(?:\/|$)/.test(h)):(P==='sports'&&h&&!/^#\/?(?:board(?:[?\/]|$)|$)/.test(h))){var n=document.getElementById('u-no-board');if(n&&app())n.remove();return show?show():false;}
// The hub stands and knows no page for this address: the board, not the message (launch-1225, mark "app"). The hub's own addresses are never
// sent on: a hub that is there and does not answer still gets the message below, and "Try again" opens the page the member was on.
if(app()&&P!=='sports'&&document.getElementById('u-hub')&&lost(h))L.replace(P==='lol'?'/#/board?sport=lol':'#/board');
setTimeout(function(){if(!r.classList.contains('scout-boot')&&!document.querySelector('#u-hub:not([hidden])'))window.scoutNoBoard();},1500);return false;};},set:function(f){show=f;}});
})();</script>"""


def upgrade_page(body, name):
    """The upgraded copy of a member page. Memoised per page OBJECT, as sports_nav is: send_shared caches the ETag + gzip by body
    identity, so a fresh copy per request would recompress the page every time."""
    tokens, lazy = ui_tokens_on(), name == "cs2" and classic_lazy_on()
    import ui_v3
    mine = name == "cs2" and ui_v3.my_sports_on()
    tokens = (tokens, ui_next_default(), fast_pages_on(), head_first_on(), page_flags(), mine, classic_board_on(), ui_v3.tools_new_on(), "app" in ui_v3.launch_parts().split(), record_page_on())   # the memo key carries every page switch
    hit = _UPGRADE_MEMO.get((id(body), name, tokens, lazy))
    if hit is not None and hit[0] is body:
        return hit[1]
    with _UPGRADE_LOCK:                                 # single flight (follow-up 2026-11-06: 700 members on a cold page built it
        hit = _UPGRADE_MEMO.get((id(body), name, tokens, lazy))      # 3 times, each copy ~0.5 MB and its own gzip)
        if hit is not None and hit[0] is body:
            return hit[1]
        return _upgrade_build(body, name, tokens, lazy)


_VIEWPORT = re.compile(rb'<meta name="viewport"[^>]*>')
_LATE_FONT = (b"const f=document.createElement('link');", b"document.head.appendChild(f);")
_LATE_SHEETS = (b"window.scoutStylesReady=", b"})));\n")


def _split_head(head):
    """(what must run first, what must stay after the page's own sheets) of the veil block: the style sheets it adds keep their place in
    the cascade, so nothing looks different; only the veil, its timer and the page's design choice move up."""
    def cut(marks):
        a = head.index(marks[0])
        return head[a:head.index(marks[1], a) + len(marks[1])]
    font, sheets = cut(_LATE_FONT), cut(_LATE_SHEETS)
    return (head.replace(font, b"", 1).replace(sheets, b"window.scoutNext=NEXT;\n", 1),
            b"<script>\n(function(){\nconst NEXT=window.scoutNext;if(NEXT){" + font + b"}\n" + sheets + b"})();\n</script>")


def _upgrade_build(body, name, tokens, lazy):
    # Runs in the head, before the original board can paint. Classic keeps its
    # tools and renderers; a failed workspace load always releases the page.
    page = body
    head = br'''<style>
html.scout-boot body{visibility:hidden!important}
html.scout-boot{background:#101215}
html.scout-boot::after{content:"Loading your workspace...";position:fixed;inset:0;display:grid;place-items:center;color:#b3becb;font:500 16px system-ui}
html.scout-boot[data-ui=next]{background:#0b0d10}html.scout-boot[data-ui=next][data-theme=light]{background:#f4f3ef}
html.scout-boot[data-ui=next]::after{content:"Loading";font:500 13px ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase;color:#8a9099}
</style><script>
(function(){
const root=document.documentElement,q=new URLSearchParams(location.search);
window.scoutClassic=q.get('view')==='classic'||q.has('slip')||q.has('p')||q.get('bv')==='1';
window.scoutBootDone=function(){root.classList.remove('scout-boot');clearTimeout(window.scoutBootTimer);};
const ck=document.cookie,NEXT=/(?:^|;\s*)scout_design=next(?:;|$)/.test(ck)||(false/*UI_NEXT*/&&!/(?:^|;\s*)scout_design=current(?:;|$)/.test(ck));
if(NEXT){root.dataset.ui='next';let t=null;try{t=localStorage.getItem('scout-theme');}catch(e){}root.dataset.theme=t==='light'?'light':'dark';
const f=document.createElement('link');f.rel='stylesheet';f.href='https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600&display=swap';document.head.appendChild(f);}
const h=location.hash;
if(!window.scoutClassic&&root.dataset.upgrade!=='sports-results'&&(!h||h==='#all-sports'||/^#(?:board(?:\/|$)|scout\/|\/(?:board|games|slips|results|record|tools|picks|alerts|books|ev|arb))/.test(h))){
root.classList.add('scout-boot');window.scoutBootTimer=setTimeout(window.scoutBootDone,8000);
}
window.scoutStylesReady=Promise.all(['/upgrade/upgrade.css','/upgrade/hub.css'].flatMap(h=>h.slice(-8)==='/hub.css'?(NEXT?['/upgrade/next-base.css','/upgrade/next.css']:[h,'/upgrade/hub-plus.css']):[h]).map(href=>new Promise(resolve=>{
const link=document.createElement('link');link.rel='stylesheet';link.href=href;link.onload=link.onerror=resolve;document.head.appendChild(link);
})));
})();
</script>'''
    tail = f'<script src="/upgrade/upgrade.js" data-page="{name}"></script>'.encode()
    mark = f'<html data-upgrade="{name}" '
    key = (id(body), name, tokens, lazy)
    tokens, nxt, fast, early, flags, mine, classic, tools, lost, record = tokens
    if nxt:                                             # UI_NEXT=1 only: the redesign is the default; one literal flips
        head = head.replace(b"(false/*UI_NEXT*/&&", b"(true/*UI_NEXT*/&&", 1)
    if tokens:                                          # flag on only: the token sheet joins the two hub sheets, nothing else moves
        head = head.replace(b"html.scout-boot{background:#101215}", b"html.scout-boot{background:#080808}", 1)
        head = head.replace(b"['/upgrade/upgrade.css','/upgrade/hub.css']", b"['/upgrade/upgrade.css','/upgrade/hub.css','" + UI_TOKENS_ROUTE.encode() + b"']", 1)
        mark += 'data-ui-tokens="1" '
    fast = fast_head(flags) if fast else b""
    if mine:                                            # before the asks, which ask for the board the address names (the app's own last
        fast = MY_SPORTS_HEAD + fast                    # place goes in front of both: ui_v3._app_copy)
    if not classic and name != "sports-results":        # an old address leaves before anything else is asked for
        fast = NO_CLASSIC_HEAD + fast
        if lost:                                        # the page's own mark (data-launch) is set later in the head, so the server reads it
            head = LOST_HEAD + head
        if name != "cs2":                               # on /lol and /sports the old page lies under the board from the start: a slow start never uncovers it
            head = head.replace(b"setTimeout(window.scoutBootDone,8000)", b"setTimeout(function(){window.scoutBootDone();window.scoutClassicMount();},30000)", 1)
    if tools:                                           # tools-new-1224: an old tool's address leaves first too
        fast = TOOLS_NEW_HEAD.get(name, b"") + fast
    if not record and name != "sports-results":
        fast = NO_RECORD_HEAD + fast
    i, j = body.rfind(b"</head>"), body.rfind(b"</body>")
    out = body
    v = _VIEWPORT.search(body, 0, max(i, 0)) if early else None
    if v and i < j:                                     # board-instant 1222: the veil and the asks first, the sheets where they were
        top, head = _split_head(head)
        body, i, j = body[:v.end()] + top + fast + body[v.end():], i + len(top) + len(fast), j + len(top) + len(fast)
    else:
        head += fast
    if 0 <= i < j:                                      # a page without its markers goes out as it is
        k = body.find(b"<body", i)
        k = body.find(b">", k) + 1 if 0 <= k < j else 0
        if lazy and 0 < k <= j:                         # the classic CS2 page waits in a template until it is shown
            out = body[:i] + head + body[i:k] + b'<template id="scout-classic">' + body[k:j] + b"</template>" + CLASSIC_MOUNT + tail + body[j:]
        else:
            out = body[:i] + head + body[i:j] + tail + body[j:]
        out = out.replace(b"<html ", mark.encode(), 1)
    if len(_UPGRADE_MEMO) > 16:                         # a handful of pages; old versions drop when a file changes
        _UPGRADE_MEMO.clear()
    _UPGRADE_MEMO[key] = (page, out)
    return out


STATS = {"requests": 0, "ms_total": 0.0, "since": time.time(), "errors_5xx": 0}
# health-12 (qa-1210): which requests answered 5xx. STATS keeps only the count, so 8 live 5xx after a deploy could not be named. The
# last RECENT_5XX_MAX: time, method, path WITHOUT the query (admin links carry ?token=), status and the body's short error text (a
# failure_body reference "ref abc123" points at the server log line). Admin only: /admin/timings "recent_5xx" - never /health.
RECENT_5XX_MAX = 50
RECENT_5XX = collections.deque(maxlen=RECENT_5XX_MAX)


def note_5xx(method, raw_path, code, data):
    """Remember one 5xx answer (bounded; never raises)."""
    try:
        err = None
        if isinstance(data, (bytes, bytearray)) and len(data) <= 600:
            try:
                d = json.loads(data)
                err = d.get("error") if isinstance(d, dict) else None
            except ValueError:
                err = None
        RECENT_5XX.append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "method": method,
                           "path": urlparse(raw_path or "").path[:200], "status": code,
                           **({"error": str(err)[:160]} if err else {})})
    except Exception:                                   # noqa: BLE001 - bookkeeping never breaks a response
        pass
LAST_MEMBER = [0.0]     # last member request on /api/* (the board worker steps aside while members are active)
_BUSY_RE = re.compile(r"cannot connect|connection|timed? ?out|timeout|getaddrinfo|temporar|unreachable|\b50[234]\b", re.I)


def failure_body(e, path=""):
    """(status, body) for an unexpected failure: members get a plain message with a short reference, the details go to the
    server log under that reference (2026-10-13 audit: 'Something went wrong: API request to https://api.bo3.gg/... failed:
    Cannot connect to host api.bo3.gg:443 ...' reached the card). An upstream that could not be reached -> 503, which the
    page retries by itself. One failure handed to many waiting requests (shared) is logged once, under one reference."""
    ref = getattr(e, "scout_ref", None)
    if ref is None:
        ref = secrets.token_hex(3)
        try:
            e.scout_ref = ref
        except Exception:
            pass
        sys.stderr.write(f"  error {ref} on {path}: {type(e).__name__}: {str(e)[:300]}\n")
        traceback.print_exc()
    busy = hltv.is_transient(e) or bool(_BUSY_RE.search(str(e)))
    return (503 if busy else 500), {"error": ("Couldn't reach a data source right now - please try again in a moment" if busy
                                              else "Something went wrong - please try again") + f" (ref {ref})"}


def smoke_ns_status():
    """GET /admin/test_ns.json: the smoke-test namespace's files and row counts (admin token). Read-only."""
    import slip_builder
    import workspace_api
    return {"header": smoke_ns.HEADER, "requires": ["X-Load-Test (admin token)", "X-Test-Member"],
            "logged_builds_own_key": sorted(smoke_ns.LOGGED_KEYS), "workspace": workspace_api.test_counts(), "studio": slip_builder.test_counts()}


def smoke_ns_purge():
    """POST /admin/test_ns/purge: delete the smoke-test namespace's own files (member state, receipts, slips, studio batches)
    and every cached copy of them; production files are never opened. -> the counts before and after (after: all zero)."""
    import slip_builder
    import workspace_api
    before = {"workspace": workspace_api.test_counts(), "studio": slip_builder.test_counts()}
    removed = workspace_api.purge_test() + slip_builder.purge_test()
    after = {"workspace": workspace_api.test_counts(), "studio": slip_builder.test_counts()}
    ok = not after["workspace"]["files"] and not after["studio"]["files"]
    return {"ok": ok, "before": before, "removed": removed, "after": after}


def token_eq(given, secret):
    """Constant-time token check on bytes (audit 54: compare_digest on str raises TypeError for any non-ASCII value, so
    a stray header or ?token= gave a 500 / a dropped POST instead of a refusal)."""
    import hmac
    return hmac.compare_digest(str(given or "").encode("utf-8", "surrogateescape"), str(secret).encode("utf-8", "surrogateescape"))


def qint(q, key, default, lo=None, hi=None):
    """An integer query parameter for the admin views: a missing or malformed value is the default (2026-10-26 audit:
    ?n=abc / ?days=abc gave a 500), clamped to [lo, hi] so no parameter can ask for an unbounded answer."""
    try:
        v = int(str(q.get(key) if q.get(key) not in (None, "") else default).strip())
    except (TypeError, ValueError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def qdates(q, max_days=31):
    """(from, to) dates of an admin export window, or (None, error) - missing / malformed / reversed / too long windows
    are a 400 with the reason, never a 500 (2026-10-26 audit: no ?from= raised TypeError inside fromisoformat)."""
    from datetime import date as _d
    try:
        d0, d1 = _d.fromisoformat(str(q.get("from") or "")), _d.fromisoformat(str(q.get("to") or ""))
    except ValueError:
        return None, "from and to must be dates (YYYY-MM-DD)"
    if d1 < d0:
        return None, "to is before from"
    if (d1 - d0).days > max_days:
        return None, f"max {max_days} days per call"
    return (d0, d1), None


# the client (or the proxy) went away mid-response, or a write timed out: nothing more can be sent on that connection -
# never counted or logged as a server failure, never a second response (audit 53)
CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)



from health_snapshot import HealthSnapshot
_HEALTH_SNAPSHOT = HealthSnapshot()


def _dota_pp_status():
    """Dota PrizePicks direct read for diagnostics: counters and state only (the error text stays out of a public page)."""
    try:
        st = __import__("dota_pp_direct").status()
        st["last_error"] = bool(st.get("last_error"))
        return st
    except Exception:
        return {"error": True}


DOTA_RELEASE_DIR = DATA_DIR / "dota_release"     # gradecore dota-release writes latest.json + look files here (offline job)
_DOTA_RELEASE = {"key": None, "doc": None}


def dota_release_status():
    """Owner tools only (/admin/diagnostics.json): the saved DOTA-REL-1 summary (counts toward the thresholds, days,
    coverage, verdict, look files). Read from the file the offline runner wrote, re-read only when it changes; nothing is
    evaluated on a request and nothing here reaches a member page or the health payload."""
    p = DOTA_RELEASE_DIR / "latest.json"
    try:
        st = p.stat()
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {"state": "not_run", "note": "No Dota release check has been saved yet."}
    if key != _DOTA_RELEASE["key"]:
        doc = None
        if st.st_size <= 2 * 1024 * 1024:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                doc = None
        _DOTA_RELEASE.update(key=key, doc=doc if isinstance(doc, dict) else None)
    doc = _DOTA_RELEASE["doc"]
    return {"state": "ok", **doc} if doc else {"state": "unreadable"}


def dota_estimates_status():
    """Owner tools only: the member estimate loader's in-memory status (indexed rows, withdrawn, reasons, identity conflicts
    withheld). Memory only, no file read; None while SCOUT_DOTA_FORECAST_SHOW is off."""
    import dota_estimates
    return dota_estimates.status() if dota_estimates.show_enabled() else None


def health_full_public(env=None):
    """SCOUT_HEALTH_FULL_PUBLIC (default off, health-16 qa-1210): "1" serves the whole /health document without the admin token."""
    return ((os.environ if env is None else env).get("SCOUT_HEALTH_FULL_PUBLIC") or "").strip().lower() in ("1", "true", "yes", "on")


def _health_diagnostics():
    # These diagnostics can wait on SQLite, Postgres or a directory scan.
    # Render liveness must not wait for them. Freshness is explicit in the response.
    return {"ok": True, "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:40], "faceit_key": bool(faceit_key()), "preload": PRELOAD_STATUS, "warm_start": WARM_START,
                                       "whop_signin": {"on": whop_auth.enabled(), "recent_errors": whop_auth.LAST_ERRORS[-3:],
                                                       "app_home": [STATS.get("app_home_found", 0), STATS.get("app_home_out", 0)]},
                                       "memory_mb": memory_mb(), "threads": threading.active_count(),
                                       "hltv": _hltv_status(public=True),
                                       "bo3_access": bo3_bridge.status(),        # br-1205: refusals / stored copies served
                                       "memory": _memory_report(),
                                       "caches": {"results": len(_RESULTS), "contexts": len(cs2_scout._CONTEXT),
                                                  "scoreboards": len(bo3._MEM), "expiring": len(bo3._TMEM)},
                                       "traffic": {"requests": STATS["requests"], "errors_5xx": STATS["errors_5xx"],
                                                   "avg_server_ms": round(STATS["ms_total"] / max(STATS["requests"], 1), 1),
                                                   "since": datetime.fromtimestamp(STATS["since"], timezone.utc).isoformat(timespec="seconds")},
                                       "storage": dict(storage_cached(), **STORAGE), "ops": ops_checks(), "dota_pp_direct": _dota_pp_status()}


# Journey 2026-11-30: the unknown-route answer for a browser page navigation (Accept: text/html, not a fetch of data): a small fixed
# page with one way back, instead of {"error": "not found"} printed on screen (a removed /results link, a mistyped address, a page
# whose switch is off). Data, admin, API, auth and asset paths keep the JSON answer byte for byte.
NOT_FOUND_PAGE = (b'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                  b'<meta name="robots" content="noindex"><title>Page not available - Prop Grader</title><style>'
                  b':root{color-scheme:dark light}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0e14;color:#f4f6fb;'
                  b'font:16px/1.5 Outfit,system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px;box-sizing:border-box}'
                  b'@media (prefers-color-scheme:light){body{background:#f6f7fa;color:#0e1220}main{background:#fff!important}}'
                  b'main{max-width:420px;width:100%;padding:28px;border-radius:16px;background:#141925}h1{margin:0 0 8px;font-size:24px;'
                  b'letter-spacing:-.02em}p{margin:0 0 20px;opacity:.8}a{display:inline-flex;align-items:center;min-height:44px;padding:0 18px;'
                  b'border-radius:10px;background:#3b6cff;color:#fff;font-weight:600;text-decoration:none}a:focus-visible{outline:2px solid #9db5ff;'
                  b'outline-offset:2px}</style></head><body><main><h1>This page is not available</h1><p>The address does not match a page '
                  b'of Prop Grader.</p><a href="/">Go to Prop Grader</a></main></body></html>')
_NOT_PAGE = ("/api/", "/admin", "/auth/", "/upgrade/", "/v3/", "/img/", "/book-logos/", "/iphone/", "/preview/workspace/api/", "/reviews/p/", "/health")


def page_navigation(path, headers):
    """True for a browser's page navigation: it asks for text/html (and says navigate when it sends Sec-Fetch-Mode) on a path
    that is not data, an asset, an auth step or an owner route."""
    if "text/html" not in (headers.get("Accept") or "") or path.startswith(_NOT_PAGE):
        return False
    mode = headers.get("Sec-Fetch-Mode")
    return not mode or mode == "navigate"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # keep-alive: browsers/Railway's proxy reuse connections
    timeout = 30                       # idle keep-alive connections are closed after 30 s

    def log_message(self, fmt, *a):
        pass                           # no line per request (700 members = thousands of log lines)

    def log_error(self, fmt, *a):
        sys.stderr.write("  " + fmt % a + "\n")

    def version_string(self):
        return "PropGrader"

    def send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        if (str(ctype).startswith("application/json") and data
                and (android_member.native(self.headers) or whop_auth._demo(self.cookie(whop_auth.COOKIE)))
                and not (headers or {}).get("Content-Encoding")):
            data = android_member.response(self.path, data)
        STATS["requests"] += 1
        STATS["ms_total"] += (time.time() - getattr(self, "_t0", time.time())) * 1000
        if hasattr(self, "_c0"):
            cpumap.answer(getattr(self, "command", None), self.path, code, self._t0, (time.thread_time() - self._c0) * 1000)
        if self.path.startswith("/api/"):
            self._note_person(code)
        if self.path.startswith("/api/search"):        # server-side seconds: request received -> response sent
            SEARCH_TIMES.append(round(time.time() - getattr(self, "_t0", time.time()), 3))
        if code >= 500:
            STATS["errors_5xx"] += 1
            note_5xx(getattr(self, "command", None), self.path, code, data)
        self._sent = True                              # a response has started: a later failure never sends a second one
        try:
            self._write_response(code, data, ctype, headers)
        except CLIENT_GONE:
            self.close_connection = True
            STATS["client_gone"] = STATS.get("client_gone", 0) + 1

    def _note_person(self, code):
        """sw-1: are people who signed in being turned away? The watch counts people, not requests, and never keeps the cookie."""
        try:
            who = self.cookie(whop_auth.COOKIE)
            if who:
                __import__("site_watch").answered(who, code)
        except Exception:                              # noqa: BLE001 - counting never breaks an answer
            pass

    def _write_response(self, code, data, ctype, headers):
        headers = dict(headers or {})
        if code == 200 and wants_gzip(data, ctype, headers, self.headers.get("Accept-Encoding")):
            gz = gzip_send(data)                                          # bandwidth 2026-11-13: the uncached answers (admin JSON
            if gz is not None:                                            # pages, research pulls, per-member JSON) went out raw
                data = gz
                headers["Content-Encoding"] = "gzip"
                vk = next((k for k in headers if k.lower() == "vary"), "Vary")
                headers[vk] = vary_with(headers.get(vk), "Accept-Encoding")
                ek = next((k for k in headers if k.lower() == "etag"), None)
                if ek and headers[ek].endswith('"') and not headers[ek].endswith('-gz"'):
                    headers[ek] = headers[ek][:-1] + '-gz"'
        self.send_response(code)
        if code != 304:                                # a 304 carries no body (and no length of one)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
        cache = headers.pop("Cache-Control", "no-store")   # no-store unless a member route says so
        self.send_header("Cache-Control", cache)
        # audit 2026-10-26: no type sniffing; the admin ?token= never travels in a Referer to another site. No frame
        # header on purpose: Whop shows the member pages inside its app frame.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", headers.pop("Referrer-Policy", "same-origin"))
        self.send_header("Permissions-Policy", headers.pop("Permissions-Policy", "geolocation=(), microphone=(), camera=(), payment=()"))
        if BUILD_ID:                                   # the running build, for open tabs' new-version notice (web/scout-build.js)
            self.send_header("X-Scout-Build", BUILD_ID)
        if smoke_ns.active():                          # smoke-test namespace: the script proves isolation before it writes
            self.send_header(smoke_ns.HEADER, "1")
        for k, v in csp_headers():                     # SCOUT_CSP / SCOUT_HSTS switches: off = nothing added here
            self.send_header(k, v)
        if seo.on() and not any(str(k).lower() == "x-robots-tag" for k in headers):
            # seo-1210: public pages indexable on the canonical host only; member / app / admin / api answers never (any host)
            tag = seo.robots_header(urlparse(self.path).path, self.headers.get("Host"), code, getattr(self, "_seo_index", False))
            if tag:
                self.send_header("X-Robots-Tag", tag)
        for k, v in headers.items():
            self.send_header(k, v)
        renew, self._renew = getattr(self, "_renew", None), None
        if renew and self._may_renew(renew, cache):    # Whop just confirmed access: the cookie carries that check (B3)
            self.send_header("Set-Cookie", whop_auth.set_cookie(*renew))
        if code in (200, 304) and "public" not in cache and str(ctype).startswith("text/html"):
            self._remember_who_sent_them()
        self.end_headers()
        if code != 304 and not getattr(self, "_head", False):   # HEAD (qa-1210 tools-14, every page): the same headers, no body
            self.wfile.write(data)
        if code in (401, 403, 404) and ai_shield.enabled():
            try:
                ai_shield.record_status(self.client_ip(), urlparse(self.path).path, code)
            except Exception:
                pass

    def _remember_who_sent_them(self):
        """An affiliate's code (?a=) or a visit from whop.com, for the plan buttons (pay.referral). Never breaks a page."""
        try:
            import pay
            c = pay.referral_cookie(self)
        except Exception as e:                         # noqa: BLE001
            sys.stderr.write(f"  referral cookie: {type(e).__name__}\n")
            return
        if c:
            self.send_header("Set-Cookie", c)

    def _may_renew(self, renew, cache):
        """signin-1223: a member's cookie never travels on an answer that is kept for others or for later (the page's scripts are 'public' and
        pass a shared cache), and an answer that was under way when the member signed out never signs them in again. Skipping loses
        nothing: the next answer carries the renewal."""
        if not whop_auth.stay_on():
            return True
        return ("no-store" in cache or "no-cache" in cache) and (not renew[0] or not whop_auth.session_ended(self.cookie(whop_auth.COOKIE)))

    def _br_body(self):
        """speed-1217: the bodies that travel as brotli - the member workspace's scripts, styles and shared API answers. The pages
        themselves and the classic routes (/api/board, /api/lol/board) keep gzip (tests/test_qol_compression.py holds them to it)."""
        return self.path.startswith((UPGRADE_API, WORKSPACE_API, "/upgrade/", "/v3/"))

    def send_shared(self, key, status, body, ctype="application/json", headers=None, keep=60, made=None):
        """A shared member body (board, LoL board, moneylines, the pages) with its once-made ETag and gzip copy:
        If-None-Match on the same body -> 304, Accept-Encoding gzip -> the compressed copy, Cache-Control private, no-cache.
        Anything that is not a 200 body goes through send() unchanged (no-store).
        made (speed-1222): this body's (etag, brotli bytes), already made in the background."""
        if status != 200 or not isinstance(body, bytes):
            return self.send(status, body, ctype, headers)
        if (str(ctype).startswith("application/json")
                and (android_member.native(self.headers) or whop_auth._demo(self.cookie(whop_auth.COOKIE)))):
            clean = android_member.response(self.path, body)
            if clean is not body:
                # A desktop ETag or precompressed buffer must never satisfy the app.
                # Keep the shared raw result and all its freshness checks intact.
                key, body, made = ("android_research", key), clean, None
        accept = self.headers.get("Accept-Encoding")
        if brotli is not None and self._br_body() and fast_pages_on() and accepts_brotli(accept) and str(ctype).lower().startswith(_GZIP_TYPES):
            etag, gz = made or encoded_br(key, body, ctype, keep)
            coding = "br"
        else:
            etag, gz = encoded(key, body, keep)
            coding = "gzip"
        use_gz = gz is not None and (coding == "br" or accepts_gzip(accept))
        h = {"Cache-Control": MEMBER_CACHE, "Vary": "Accept-Encoding",
             "ETag": etag[:-1] + ('-br"' if coding == "br" else '-gz"') if use_gz else etag}
        h.update(headers or {})
        if etag_matches(self.headers.get("If-None-Match"), etag):
            STATS["not_modified"] = STATS.get("not_modified", 0) + 1
            return self.send(304, b"", ctype, h)
        if use_gz:
            h["Content-Encoding"] = coding
        return self.send(200, gz if use_gz else body, ctype, h)

    def cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def member(self):
        """The signed-in Whop member's session (or None) - read once per request. When this read re-checked access with
        Whop and got a clear answer, the response re-issues the cookie with that check (2026-10-13 audit: the check time in
        the cookie was never refreshed, so after a restart every request of a member signed in 6+ h ago asked Whop again)."""
        if not whop_auth.enabled():
            return None
        if getattr(self, "_sess", False) is False:
            raw = self.cookie(whop_auth.COOKIE)
            demo = whop_auth._demo(raw)
            # Never give a copied demo ticket access to another installation's data.
            s = whop_auth.session(raw) if not demo or demo.matches_install(raw, self.cookie(demo.INSTALL)) else None
            self._renew = (s or {}).pop("renew", None)
            self._sess = s
        return self._sess

    def signed_out(self):
        """Signed-out landing (2026-10-24): Whop sign-in is on and the request carries no valid session cookie (never
        signed in, signed out, expired). Decided from the signed cookie alone - no Whop call, no cookie written. A
        signed-in visitor (member or not) and the owner's load tests get the pages exactly as before. Asked for pages only."""
        if not whop_auth.enabled() or self.load_test():
            return False
        raw = self.cookie(whop_auth.COOKIE)
        if whop_auth._demo(raw):
            if self.member():
                return False
            self._renew = ("", 0)
            return True
        if whop_auth.cookie_valid(raw):
            return False
        if whop_auth.session_ended(self.cookie(whop_auth.COOKIE)):
            self._renew = ("", 0)                      # a signed-out cookie a late answer put back: this page takes it away
        return True

    def allowed(self):
        """Grading/search/board: paid Whop members (and the owner's load tests) only. On Railway the data
        stays locked if the Whop settings are ever missing - it never opens up to everyone."""
        if not whop_auth.enabled():
            return not (os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_ENVIRONMENT_NAME")
                        or os.environ.get("REQUIRE_WHOP") or os.environ.get("RENDER"))   # Render sets RENDER=true itself
        if self.load_test():
            return True
        sess = self.member()
        return bool(sess and sess["ok"])

    def redirect(self, location, cookies=()):
        STATS["requests"] += 1
        self.send_response(302)
        self.send_header("Location", location)
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self._remember_who_sent_them()
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _shield_exempt(self, reason):
        """A cooldown is per address, and one address can be a phone network, a campus or a proxy: it never stops a signed-in member
        or the sign-in pages (they keep their own 120-per-window limit). Probe paths stay refused for everyone."""
        path = urlparse(self.path).path
        if reason != "cooldown" or ai_shield.is_recon_path(path):
            return False
        if path.startswith("/auth/"):
            return True
        self._sess = False                             # this request's own cookie: a proxy connection serves many visitors
        try:
            return bool(self.member())
        except Exception:
            return False

    def do_GET(self):
        if ai_shield.enabled():
            ok, retry_after, reason = ai_shield.check(self.client_ip(), urlparse(self.path).path)
            if not ok and not self._shield_exempt(reason):
                self._t0, self._c0 = time.time(), time.thread_time()
                if reason == "cooldown":
                    return self.send(429, {"error": "Too many requests"}, headers={"Retry-After": str(retry_after)})
                return self.send(404, {"error": "not found"})
        with smoke_ns.scope(self.smoke_member()):
            return self._do_get()

    def do_HEAD(self):
        """qa-1210 tools-14: HEAD answered 501 Not Implemented on every page (uptime monitors and some link unfurlers ask HEAD /). The
        GET routing answers it - same status, headers and Content-Length, no body (keep-alive stays in step). The sign-in steps
        (/auth/...) answer 405: a HEAD from a link scanner never starts or completes a Whop sign-in. This replaces seo-1210's narrower
        rule (public pages only, 501 elsewhere): crawlers still get the public pages, with the GET's X-Robots-Tag.
        rel-1210b review: /admin... answers 405 too - several admin GETs write (settle_now, reopen, fix_scope_settlements?apply=1,
        settlement_audit?apply=1), and a monitor or unfurler sending HEAD to a bookmarked admin link must never run them."""
        self._head = True
        try:
            path = urlparse(self.path).path
            if path.startswith("/auth/") or path in ("/admin", "/account/demo") or path.startswith("/admin/"):
                self._t0, self._c0 = time.time(), time.thread_time()
                return self.send(405, {"error": "method not allowed"}, headers={"Allow": "GET"})
            return self.do_GET()
        finally:
            self._head = False

    def smoke_member(self):
        """The smoke-test namespace member: the owner's load-test header (admin token) AND a non-empty X-Test-Member.
        A plain load test, a forged X-Test-Member and every member request -> None (unchanged)."""
        sfx = smoke_ns.clean(self.headers.get("X-Test-Member"))
        return sfx if sfx and self.load_test() else None

    def _do_get(self):
        self._t0, self._c0 = time.time(), time.thread_time()
        REQUESTS_SEEN[0] += 1
        self._sess, self._renew = False, None           # per request (a kept-alive connection reuses this handler)
        self._sent = False
        self._seo_index = False                         # seo-1210: set only where a public page is sent
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/account/demo":
                import reviewer_account
                return reviewer_account.handle_get(self)
            if whop_auth._demo(self.cookie(whop_auth.COOKIE)):
                if u.path in ("/reviews", "/api/reviews/me") and (self.member() or {}).get("reviewer"):
                    return reviews.demo_page(self, sys.modules[__name__], u.path)
                if u.path == "/auth/logout":
                    import account_delete
                    if self.member():
                        whop_auth.end_session(self.cookie(whop_auth.COOKIE))
                    self._sess, self._renew = None, None
                    return self.redirect("/", [whop_auth.set_cookie("", 0), *account_delete.drop_note(self)])
                if (u.path.startswith(("/admin", "/pay", "/auth/apple/", "/alerts/", "/api/slip_studio/tails"))
                        or u.path == "/api/reviews/me" or u.path == "/" and q.get("pay")
                        or u.path in ("/auth/login", "/auth/callback") and self.member()):
                    return self.send(403, {"error": "demo_restricted"}, headers={"Cache-Control": "no-store"})
            if seo.on() and seo.handles(u.path):        # seo-1210: robots / sitemap / icons / manifest / sport pages (off = unknown route)
                return seo.handle_get(self, sys.modules[__name__], u.path)
            if u.path in LANDING_IMAGES:
                return self.send(200, web_file(u.path.lstrip("/")), "image/webp", {"Cache-Control": "public, max-age=86400"})
            if landing_media.handles(u.path):           # the public pages' recording of the app: byte ranges, or an iPhone never plays it
                return landing_media.handle_get(self, sys.modules[__name__], u.path)
            if u.path in BOOK_LOGOS:
                f, ct = BOOK_LOGOS[u.path]
                return self.send(200, web_file(f), ct, {"Cache-Control": "public, max-age=604800"})
            if u.path in ("/tour/", "/start/"):             # a typed or pasted slash: the page itself, with the ad's tags kept
                return self.redirect(u.path[:-1] + ("?" + u.query if u.query else ""))
            if u.path == "/tour":
                import tour_v2
                return tour_v2.handle_get(self, sys.modules[__name__])
            if u.path in ("/pay", "/pay/done"):            # pay-1223: Whop's own checkout form in our look; SCOUT_PAY=0 (in the iPhone app SCOUT_PAY_APP=0) = handed on to Whop's page
                import pay
                return pay.handle_get(self, sys.modules[__name__], u.path, q)
            if u.path == "/" and q.get("pay"):              # the same page inside the iPhone app, where only "/" stands without the app's own bar
                import pay
                in_app = pay.asked_in_app(self, u.path, q)
                if in_app:
                    return pay.handle_get(self, sys.modules[__name__], in_app, q, at_front=True)
            if u.path == "/" and "account" in q and whop_auth.delete_on():      # delacct-1224: at "/" for the same reason
                import account_delete
                if account_delete.asked(q) and account_delete.handle_get(self, sys.modules[__name__], q):
                    return
            if u.path.startswith("/iphone/"):           # Exact public art/font allowlist. No account or example files.
                import iphone_welcome as welcome
                resource = u.path[len(welcome.PREFIX):]
                if resource in welcome.ASSETS:
                    return self.send_shared(("iphone", resource), 200, web_file("iphone/" + resource),
                                            welcome.ASSETS[resource], keep=600)
            if u.path in SITE_ICONS:                        # favicon-1210: the brand mark for browser tabs + search results (public, any host)
                f, ct = SITE_ICONS[u.path]
                return self.send(200, web_file("icons/" + f), ct, {"Cache-Control": "public, max-age=604800"})
            if u.path == "/sw.js":                          # notify-1227: shows a notification and opens it, nothing else; off = unknown route
                import notify_devices
                script = notify_devices.worker_script(self)
                if script is not None:
                    return self.send(200, script, "text/javascript; charset=utf-8", {"Cache-Control": "no-cache"})
            if u.path == "/.well-known/assetlinks.json":
                if (self.headers.get("Host") or "").lower() not in ("cs2-scout.onrender.com", "cs2-scout.onrender.com:443"):
                    return self.send(404, {"error": "not found"})
                return self.send(200, json.dumps(_android_asset_links()).encode("utf-8"), "application/json",
                                 {"Cache-Control": "public, max-age=300"})
            if u.path == AASA_PATH:                         # aasa-1220: public on any host, before every gate
                return self.send(200, web_file(".well-known/apple-app-site-association"), "application/json",
                                 {"Cache-Control": "public, max-age=3600"})
            if u.path == APPLE_PAY_PATH:
                return self.send(200, web_file(APPLE_PAY_PATH[1:]), "application/octet-stream", {"Cache-Control": "public, max-age=3600"})
            if u.path in ("/landing/og.png", "/landing/iphone-1227.png"):   # original public link art only, no data calls
                return self.send(200, web_file(u.path[1:]), "image/png", {"Cache-Control": "public, max-age=86400"})
            if u.path in ("/support", "/support/"):          # the address people (and the App Store) try first
                return self.redirect("/contact")
            if legal.handles(u.path):                       # legal-1210: /terms /privacy /contact, public on every host (no flag)
                return legal.handle_get(self, u.path)
            if reviews.handles_get(u.path):                 # public like /record: served before the signed-out landing gate
                return reviews.handle_get(self, sys.modules[__name__], u.path, q)
            if u.path in ('/record','/sports/results') and not record_page_on():      # shared pictures and old links still name it
                return self.redirect('/')
            if u.path in ('/record','/record.js','/api/record','/api/record/slips'):
                if not record_page_on() or os.environ.get('SCOUT_PUBLIC_RECORD') != '1' or (u.path == '/api/record/slips' and os.environ.get('SCOUT_PUBLIC_RECORD_SLIPS') != '1'):
                    return self.send(404, {'error':'not found'})
                if u.path == '/api/record/slips':
                    sport=q.get('sport','cs2')
                    if sport not in ('cs2','lol','nba','nfl'):
                        return self.send(400,{'error':'unsupported sport'})
                    def slips_read():                   # one bounded read-only query per window for all four sports
                        import public_record, workspace_api
                        try:return 200,json.dumps(public_record.read_slips(workspace_api.data_dir()/'workspace.db'),allow_nan=False).encode()
                        except Exception:return 503,b'{"error":"slips_unavailable"}'
                    def slips_sport():
                        st,body=shared(('public_record_slips',),slips_read,ttl=300)
                        return (200,json.dumps({'sport':sport,**json.loads(body)[sport]}).encode()) if st==200 else (st,body)
                    status,body=shared(('public_record_slips',sport),slips_sport,ttl=300)
                    return self.send_shared(('public_record_slips',sport),status,body,keep=300)
                if u.path != '/api/record':
                    name,ctype=('record.html','text/html; charset=utf-8') if u.path=='/record' else ('record.js','text/javascript; charset=utf-8')
                    asset=web_file(name)
                    if name=='record.html' and self._v3_on():                              # v3 (web/UI_V3.md): styling only
                        return self.send_shared(('public_record_asset',name,'v3'),200,ui_v3.page(asset,'record'),ctype,keep=600)
                    if name=='record.html' and ui_next_default():asset=public_next(asset)      # styling only
                    return self.send_shared(('public_record_asset',name,name=='record.html' and ui_next_default()),200,asset,ctype,keep=600)
                sport=q.get('sport','cs2')
                if sport not in ('cs2','lol','nba','nfl'):
                    return self.send(400,{'error':'unsupported sport'})
                def record_read():
                    import public_record
                    try:return 200,json.dumps(public_record.read(sys.modules[__name__],sport),allow_nan=False).encode()
                    except Exception:return 503,b'{"error":"record_unavailable"}'
                key=('public_record',sport,os.environ.get('SCOUT_RECORD_STATUS')=='1',os.environ.get('SCOUT_PUBLIC_RECORD_SLIPS')=='1',
                     os.environ.get('SCOUT_RECORD_RELIABILITY')=='1',units_all.key())
                status,body=shared(key,record_read,ttl=300)
                return self.send_shared(key,status,body,keep=300)
            if u.path == "/scout-ui.css":
                return self.send_shared(("asset", "scout-ui"), 200, web_file("scout-ui.css"), "text/css; charset=utf-8",
                                        self._long_lived(u, q, "scout-ui.css"), keep=600)
            if u.path.startswith(("/v3/", ui_v3.PREVIEW)) and self._v3_route(u, q):   # v3 (web/UI_V3.md): False = not sent, so
                return                                                              # off / not the owner = the unknown-route answer below
            if u.path.startswith("/img/") and self._img_route(u, q):                       # v3 card pictures (img_cache.py): v3 off =
                return                                                              # the unknown-route answer below
            if u.path == "/alerts/unsubscribe":
                return self.send(*unsubscribe_page(q.get("m"), q.get("t")))
            if u.path.startswith("/admin/storage/"):     # storage-1123 zero-loss tools (storage_ops.py): admin token or 403,
                import storage_ops                       # checked before any lock or read; bounded, single-flight reads
                if not self.authed(q.get("token")):
                    return self.send(403, {"error": "forbidden"})
                return storage_ops.handle_get(self, u.path, q)
            if u.path == "/health":
                __import__("orderly_stop").answered()    # the site was answering: what the note of an orderly stop has to prove
                if not (health_full_public() or self.authed(q.get("token"))):
                    # health-16 (qa-1210): anyone may ask whether the service is up and which commit runs (deploy checks: smoke_live,
                    # verify_workflows); memory, processes, the internal sports host, transport errors and ops states are for the
                    # admin token only (opsget sends it). SCOUT_HEALTH_FULL_PUBLIC=1 = the whole document for everyone (rollback)
                    return self.send(200, {"ok": True, "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:40],
                                           "preload": PRELOAD_STATUS, "warm_start": WARM_START})
                ws_ = sys.modules.get("workspace_sports")      # bandwidth 2026-11-13: private-network sports reads (never imported here)
                return self.send(200, {**_HEALTH_SNAPSHOT.read(_health_diagnostics), "ok": True,
                                       "offer_controls": live_offer_controls.status(),
                                       "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:40],
                                       **({"sports_transport": ws_.transport_status()} if ws_ and hasattr(ws_, "transport_status") else {})})
            if u.path == "/health/watch":                # sw-1: what is wrong right now, in fixed words, from memory (site_watch.public);
                import site_watch                        # the GitHub look reads it. SCOUT_SITE_WATCH=0 = {"on": false}
                if q.get("from") == "outside":
                    site_watch.note_outside()
                return self.send(200, site_watch.public(time.time() - STATS["since"]), headers={"Cache-Control": "no-store"})
            if u.path.rstrip("/") in OFFER_PATHS:        # the win-back link: the landing's own bytes for every visitor
                if self._v3_on():
                    return self.send_shared(("page", "landing", "v3"), 200, landing_v3_page(), "text/html; charset=utf-8", keep=600)
                return self.send_shared(("page", "landing", ui_next_default()), 200, landing_page(), "text/html; charset=utf-8", keep=600)
            if u.path == "/" and self._find_signin(u):      # our other address, opened by somebody who may be signed in on the member one
                return
            if u.path == "/" and self._app_first_page(u):   # the iPhone app, opened by someone without a board
                return
            if u.path in LANDING_PATHS and landing_route(u.path) and self.signed_out():     # signed-out visitors only
                # The iOS applicationNameForUserAgent distinguishes just the signed-out launch (_app_first_page above). A valid
                # member session, shared offer, offer link or ordinary Safari visit follows the existing route unchanged.
                v3 = self._v3_on()
                self._seo_index = u.path == "/"         # seo-1210: the landing at '/' is the public page ('/' signed in = the board)
                vary = {"Vary": "Accept-Encoding, User-Agent, Cookie"} if self._seo_index else None
                if v3:
                    return self.send_shared(("page", "landing", "v3"), 200, landing_v3_page(), "text/html; charset=utf-8", headers=vary, keep=600)
                return self.send_shared(("page", "landing", ui_next_default()), 200, landing_page(), "text/html; charset=utf-8", headers=vary, keep=600)
            if (u.path == "/sports" or u.path.startswith(("/sports/", "/api/sports/"))) and self._sports_on(u.path, q):
                return self._sports_route(u, q)          # the ONE sports hook: flags off = this line does nothing
            if u.path in WORKSPACE_ROUTES and self._workspace_on(q):    # not allowed = the unknown-route answer below
                name, ctype = WORKSPACE_ROUTES[u.path]
                return self.send_shared(("workspace", name), 200, web_file(name), ctype, keep=600)
            if u.path.startswith(WORKSPACE_API) and self._workspace_on(q):
                return self._workspace_api("GET", u.path, q)
            if u.path == UI_NEXT_PREVIEW + "/landing" and self._upgrade_on(q):      # the redesigned signed-out page, for a member to look at
                landing_page()
                return self.send_shared(("page", "landing", "next"), 200, landing_next(), "text/html; charset=utf-8", keep=600)
            if u.path == UI_PREV_PATH and self._upgrade_on(q):          # the design before the redesign, for this browser (rollback comparison)
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                return self.redirect("/#all-sports", cookies=(f"{UI_NEXT_COOKIE}=current; Max-Age=7776000; Path=/; SameSite=Lax{secure}",))
            if u.path == UI_NEXT_PREVIEW and self._upgrade_on(q):       # not allowed = the unknown-route answer below
                # the redesign preview: a cookie for this browser, then the board. ?off=1 goes back to the current design.
                want = "current" if q.get("off") in ("1", "true") else "next"
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                return self.redirect("/#all-sports", cookies=(f"{UI_NEXT_COOKIE}={want}; Max-Age=7776000; Path=/; SameSite=Lax{secure}",))
            if u.path in UPGRADE_ROUTES and self._upgrade_on(q):        # not allowed = the unknown-route answer below
                name, ctype = UPGRADE_ROUTES[u.path]
                # speed-1222: a name made from these very bytes is kept for good; any other ask gets the copy that is refreshed behind the page
                return self.send_shared(("upgrade", name), 200, web_file(name), ctype, self._long_lived(u, q, name) or {"Cache-Control": "public, max-age=120, stale-while-revalidate=86400"}, keep=600)
            if u.path == UI_TOKENS_ROUTE and ui_tokens_on() and self._upgrade_on(q):    # SCOUT_UI_TOKENS only
                return self.send_shared(("upgrade", "upgrade-tokens.css"), 200, web_file("upgrade-tokens.css"), "text/css; charset=utf-8", headers={"Cache-Control": "public, max-age=120, stale-while-revalidate=86400"}, keep=600)
            if u.path == PICKEM_EV_ROUTE and os.environ.get("SCOUT_PICKEM_EV", "").strip() == "1" and self._upgrade_on(q):
                return self.send_shared(("upgrade", "upgrade-ev.js"), 200, web_file("upgrade-ev.js"), "text/javascript; charset=utf-8",
                                        self._long_lived(u, q, "upgrade-ev.js") or {"Cache-Control": "public, max-age=120, stale-while-revalidate=86400"}, keep=600)
            if u.path == POTD_ROUTE and potd_on() and self._upgrade_on(q):      # potd-1: off = the unknown-route answer below
                return self.send_shared(("upgrade", "upgrade-potd.js"), 200, web_file("upgrade-potd.js"), "text/javascript; charset=utf-8",
                                        self._long_lived(u, q, "upgrade-potd.js") or {"Cache-Control": "public, max-age=120, stale-while-revalidate=86400"}, keep=600)
            if u.path == REVIEW_ASK_ROUTE and review_ask_on() and self._upgrade_on(q):    # ra-1210: off = the unknown-route answer below
                return self.send_shared(("upgrade", "upgrade-review-ask.js"), 200, web_file("upgrade-review-ask.js"), "text/javascript; charset=utf-8",
                                        self._long_lived(u, q, "upgrade-review-ask.js") or {"Cache-Control": "public, max-age=120, stale-while-revalidate=86400"}, keep=600)
            if u.path.startswith(UPGRADE_API) and self._upgrade_on(q):
                return self._workspace_api("GET", u.path, q, prefix=UPGRADE_API)
            if u.path in ("/", "/index.html"):
                if self._sports_on("/sports"):                          # sports nav link: SPORTS_UI only (else unchanged)
                    if self._upgrade_on(q):
                        return self.send_shared(*self._v3(*member_page(("page", "index", "sports", "upgrade"), upgrade_page(sports_nav(page()), "cs2")), "cs2"), "text/html; charset=utf-8", keep=600)
                    return self.send_shared(*self._v3(("page", "index", "sports"), sports_nav(page()), "cs2"), "text/html; charset=utf-8", keep=600)
                if self._upgrade_on(q):
                    return self.send_shared(*self._v3(*member_page(("page", "index", "upgrade"), upgrade_page(page(), "cs2")), "cs2"), "text/html; charset=utf-8", keep=600)
                return self.send_shared(*self._v3(("page", "index"), page(), "cs2"), "text/html; charset=utf-8", keep=600)
            if u.path == "/lol" and lol_public():                       # the member LoL page (owner's release switch)
                if self._sports_on("/sports"):
                    if self._upgrade_on(q):
                        return self.send_shared(*self._v3(*member_page(("page", "lol", "sports", "upgrade"), upgrade_page(sports_nav(build_stamp(web_file("lol.html"))), "lol")), "lol"), "text/html; charset=utf-8", keep=600)
                    return self.send_shared(*self._v3(("page", "lol", "sports"), sports_nav(build_stamp(web_file("lol.html"))), "lol"), "text/html; charset=utf-8", keep=600)
                if self._upgrade_on(q):
                    return self.send_shared(*self._v3(*member_page(("page", "lol", "upgrade"), upgrade_page(build_stamp(web_file("lol.html")), "lol")), "lol"), "text/html; charset=utf-8", keep=600)
                return self.send_shared(*self._v3(("page", "lol"), build_stamp(web_file("lol.html")), "lol"), "text/html; charset=utf-8", keep=600)
            if u.path == "/api/lol/board" and lol_public():
                if not self.allowed():
                    sess = self.member()
                    return self.send(401, {"error": "members_only", "signed_in": bool(sess), "upgrade": whop_auth.upgrade_url(), "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED),
                                           "plans": plans.public_list()})
                raw_ = lol_member_board()
                if not raw_:
                    return self.send(503, {"error": "lol board not ready"})
                import workspace_lol                       # std-1: the letters members read on the main board, made once per LOL_SHOWN_S
                st_, body = shared(("lolboard_shown", hash(raw_)), lambda: (200, workspace_lol.shown_board(raw_)), ttl=LOL_SHOWN_S)   # a new board or switch: a new copy
                return self.send_shared(("lolboard",), st_, body, keep=300)
            # ---- Sign in with Whop (paid product only). Off until the WHOP_* variables are set.
            if u.path == "/auth/apple/status":
                import apple_purchase
                return self.send(200, apple_purchase.readiness(self.headers.get("Host"), u.query),
                                 headers={"Cache-Control": "private, no-store"})
            if u.path == "/auth/apple/check":
                return self._apple_check()
            if u.path == "/auth/me":
                sess = self.member()
                if sess and sess.get("reviewer"):
                    return self.send(200, {"required": True, "signed_in": True, "member": True, "reviewer": True,
                                           "billing": "demo", "name": sess["name"], "plans": [],
                                           "slip_studio": False, "lol": lol_public()}, headers={"Cache-Control": "private, no-store"})
                return self.send(200, {"required": whop_auth.enabled(), "signed_in": bool(sess), "plans": plans.public_list(),
                                       "member": bool(sess and sess["ok"]), "name": (sess or {}).get("name"),
                                       "upgrade": whop_auth.upgrade_url(), "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED), "slip_studio": SLIP_STUDIO, "lol": lol_public(),
                                       **({"past_due": True} if sess and not sess["ok"] and whop_auth.past_due(sess.get("user")) else {}),
                                       **({"billing": "apple"} if sess and sess.get("billing_provider") == "apple" else {}),
                                       **({"pp_open_link": True} if PP_OPEN_LINK else {})})
            if u.path == "/auth/login" and whop_auth.enabled():
                import pay
                if not studio_rate_ok(self.client_ip(), bucket=_LOGIN_HITS, limit=120):
                    return self.redirect("/?signin_error=failed")
                # journey 2026-11-30: ?next= is a NEXT_PAGES key or one of the app's own pages (reviews.safe_next: path allow-list,
                # strict query/fragment characters, never a host, /admin, /api or a token); a bare link returns to the same-host
                # page it was pressed on (its Referer path + query). Anything else = no target, and a stale one is cleared.
                target = (reviews.safe_next(q["next"]) if q.get("next") else None) or (
                    None if q.get("next") else reviews.next_from_referer(self.headers.get("Referer"), self.headers.get("Host")))
                canonical = whop_auth.login_origin_redirect(self.headers.get("Host"))
                if canonical:
                    if target:
                        canonical += "?next=" + quote(q["next"] if q.get("next") in reviews.NEXT_PAGES else target, safe="")
                    sent_by = pay.referral_login(self, q)[0]            # an affiliate's code goes along: the plan buttons after the sign-in are there
                    if sent_by:
                        canonical += ("&" if target else "?") + sent_by
                    note = whop_auth.find_on() and seo.canonical_host(self.headers.get("Host"))
                    return self.redirect(canonical, [whop_auth.home_note("1")] if note else ())
                if whop_auth.stay_on() and not (q.get("fresh") == "1" and whop_auth.delete_on()) and (self.member() or {}).get("ok"):
                    # signed in here already, coming from our other address (the cookie is host-only) or an old tab: no second Whop sign-in.
                    # Without a membership the way stays through Whop ("Check again", another account).
                    return self.redirect(target or "/", [whop_auth.set_cookie(*self._renew)] if self._renew else ())
                url, pkce = whop_auth.start_login()
                cookies = [f"{whop_auth.PKCE_COOKIE}={pkce}; Max-Age=900; Path=/; HttpOnly; Secure; SameSite=Lax"]
                if target:      # a NEXT_PAGES key as it is, a page target base64url-encoded - re-checked when the callback reads it
                    cookies.append(f"{reviews.NEXT_COOKIE}={reviews.next_cookie_value(target)}; Max-Age=900; Path=/; HttpOnly; Secure; SameSite=Lax")
                elif self.cookie(reviews.NEXT_COOKIE):
                    cookies.append(f"{reviews.NEXT_COOKIE}=; Max-Age=0; Path=/")
                return self.redirect(url, cookies + pay.referral_login(self, q)[1])
            if u.path == "/auth/callback" and whop_auth.enabled():
                if not studio_rate_ok(self.client_ip(), bucket=_CALLBACK_HITS, limit=120):
                    return self.redirect("/?signin_error=failed")
                value, msg = whop_auth.finish_login(q.get("code", ""), q.get("state", ""),
                                                     self.cookie(whop_auth.PKCE_COOKIE))
                back = reviews.next_from_cookie(self.cookie(reviews.NEXT_COOKIE)) or "/"      # validated again, else /
                if not value and (self.member() or {}).get("ok"):       # an old answer opened again by somebody who is signed in: their page, no error
                    return self.redirect(back, [whop_auth.set_cookie(*self._renew)] if self._renew else ())
                if not value:      # a fixed code; the page has the words. A page target keeps its address (and its cookie, for the retry)
                    if back.partition("?")[0].partition("#")[0] in ("/lol", "/sports", "/sports/") or back.startswith(("/?", "/#")):
                        path, hash_, frag = back.partition("#")
                        return self.redirect(path + ("&" if "?" in path else "?") + "signin_error=" + whop_auth.error_code(msg) + hash_ + frag)
                    return self.redirect("/?signin_error=" + whop_auth.error_code(msg))
                import account_delete
                return self.redirect(back, [whop_auth.set_cookie(value, whop_auth.sign_in_age(value)),
                                            f"{whop_auth.PKCE_COOKIE}=; Max-Age=0; Path=/",
                                            f"{reviews.NEXT_COOKIE}=; Max-Age=0; Path=/", *account_delete.drop_note(self)])
            if u.path == whop_auth.HOME_PATH and whop_auth.enabled() and whop_auth.find_on():
                return self._signin_home(q)
            if u.path == "/auth/logout":
                import account_delete
                import notify_devices
                whop_auth.end_session(self.cookie(whop_auth.COOKIE))
                return self.redirect("/", [whop_auth.set_cookie("", 0), *account_delete.drop_note(self), *notify_devices.signed_out(self),
                                           *whop_auth.apple_note(self.cookie(whop_auth.COOKIE), self.cookie(whop_auth.APPLE_NOTE))])
            if u.path in ("/api/search", "/api/grade", "/api/board", "/api/line_check", "/api/match_compare", "/api/moneylines", "/api/moneyline-games", "/api/veto",
                          "/api/slip_studio/batch", "/api/slip_studio/capacity", "/api/slip_studio/history", "/api/slip_studio/tails",
                          "/api/results") and not self.allowed():
                sess = self.member()
                return self.send(401, {"error": "members_only", "signed_in": bool(sess),
                                       "upgrade": whop_auth.upgrade_url(), "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED), "plans": plans.public_list()})
            if u.path == "/api/search":
                return self.search(q.get("q", "").strip())
            if u.path.startswith("/api/") and u.path not in ("/api/board", "/api/moneylines", "/api/moneyline-games", "/api/slip_studio/batch",
                                                             "/api/slip_studio/capacity", "/api/slip_studio/history",
                                                             "/api/slip_studio/tails", "/api/results"):
                LAST_MEMBER[0] = time.time()      # research reads are cheap: they don't make the board worker step aside
            if u.path == "/api/moneylines":
                return self.moneylines()
            if u.path == "/api/moneyline-games":
                import workspace_api
                import workspace_game_books
                league = q.get("league")
                srv = sys.modules[__name__]
                if league not in ("lol", "nba", "nfl", "soccer", "tennis") or not workspace_api.access(self, srv, q).get(league):
                    return self.send(404, {"error": "not found"})
                status, body = workspace_game_books.moneylines(srv, league)
                # X-Served-At: the server's clock as this shared copy leaves, so the page ages each quote on the server's clock
                return self.send_shared(("winner_games", league), status, body,
                                        headers={"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})
            if u.path == "/api/slip_studio/batch":
                return self.studio_batch(q)
            if u.path == "/api/slip_studio/history":
                return self.studio_history()
            if u.path == "/api/slip_studio/capacity":
                return self.studio_capacity(q)
            if u.path == "/api/slip_studio/tails":       # PP_OPEN_LINK: the owner's Underdog slips members can tail
                if not (PP_OPEN_LINK and SLIP_STUDIO):
                    return self.send(404, {"error": "not found"})
                if not self.studio_member():
                    return self.send(401, {"error": "members_only"})
                st_, body_ = shared(("ud_tails",), lambda: (200, json.dumps(studio_tails_payload(), default=str).encode()), ttl=5)
                return self.send_shared(("ud_tails",), st_, body_, keep=5)
            if u.path == "/api/veto":                    # map veto panel of one match (Matchroom): a stored answer, no compute
                mid_ = (q.get("match") or "")[:40]
                if not re.fullmatch(r"hltv:\d{1,9}", mid_):
                    return self.send(400, {"error": "match must be an HLTV match id (hltv:<id>)"})
                st_, body_ = shared(("veto", mid_), lambda: (200, veto_body(mid_)), ttl=VETO_TTL)
                return self.send_shared(("veto", mid_), st_, body_)
            if u.path == "/api/match_compare":
                bad_ = match_compare_problem(q)
                if bad_:
                    return self.send(400, {"error": bad_})
                if not self.load_test() and not studio_rate_ok(self.rate_key(), bucket=_MC_HITS, limit=MC_PER_MIN):
                    return self.send(429, {"error": f"Too many requests - limit is {MC_PER_MIN} a minute"})
                bk_ = "prizepicks" if q.get("book") == "prizepicks" else "underdog"
                # the team names are part of the key (2026-10-13 audit: matches found on HLTV / Polymarket / PandaScore send
                # no BO3.gg slugs, so two matches with the same start shared one answer - another match's table)
                k_ = ("mcmp", q.get("team_slug"), q.get("opp_slug"), comparison._norm(q.get("team")), comparison._norm(q.get("opponent")),
                      q.get("start"), q.get("maps") or "12", bk_, (q.get("match") or "")[:120], units_all.key())    # ua-1: its stakes

                def _mc():
                    return 200, json.dumps(dict(match_compare(q.get("team_slug"), q.get("opp_slug"), q.get("team", ""), q.get("opponent", ""),
                                                              q.get("start"), q.get("maps") or "12", bk_, (q.get("match") or "")[:120] or None),
                                                book=bk_), default=str).encode()
                st_, body_ = shared(k_, _mc, ttl=120)
                return self.send_shared(k_, st_, body_, keep=120)     # gzip + ETag/304 once per shared body (audit 2026-10-26)
            if u.path == "/api/line_check":
                # before a pick goes on a slip: the line Underdog shows NOW for this player / stat / maps
                book = "prizepicks" if q.get("book") == "prizepicks" else "underdog"
                try:
                    ub = prizepicks.board() if book == "prizepicks" else underdog.board()
                    lc_ = comparison.line_check(ub, q.get("player", ""), q.get("prop", "kills"), q.get("maps", "12"),
                                                q.get("line"), q.get("team"), q.get("start"), pid=q.get("pid") or None,
                                                id_map=ud_id_map(ub["rows"]) if book == "underdog" else {},
                                                book=book, odds_type=q.get("lt") or "standard",
                                                side=q.get("side") or None, opponent=q.get("opponent") or None)
                    # the slip lock rule (earlier of the platform's current start and the graded match's)
                    checked = slip_lock(lc_, q.get("start"), (q.get("ms") or "")[:40] or None, (q.get("lk") or "")[:40] or None)
                    offer_id = q.get("rid")
                    if checked.get("status") == "verified" and not offer_id:
                        # Single-player cards have no saved board row id. Resolve
                        # only the unique exact offer the existing check verified;
                        # the adapter still joins its server-owned canonical IDs.
                        ids = {str(r["id"]) for r in checked.get("rows", [])
                               if r.get("id") and r.get("line") == float(q["line"])
                               and r.get("side_offered") is True and not r.get("alt")
                               and (r.get("odds_type") or "standard") == "standard"}
                        if len(ids) == 1:
                            offer_id = ids.pop()
                    if checked.get("status") == "verified" and offer_id:
                        checked["line_advantages"] = slip_line_advantages([{
                            "row_id": offer_id, "book": book, "nick": q.get("player"),
                            "prop": q.get("prop", "kills"), "scope": q.get("maps", "12"),
                            "line": float(q["line"]), "side": q.get("side"), "player_id": q.get("pid")}])
                    return self.send(200, checked)
                except Exception:
                    return self.send(200, comparison.line_check(None, "", "", "", failed=True, book=book))
            if u.path == "/api/grade":
                with _MG_LOCK:
                    MEMBER_GRADES[0] += 1
                try:
                    return self.grade(q)
                finally:
                    with _MG_LOCK:
                        MEMBER_GRADES[0] -= 1
            if u.path == "/api/results":
                # the stored, immutable P1 scorecard export (learning cycle), summarised for members - shared by every
                # member for 5 minutes; never recomputes a forecast
                st_, body_ = shared(("results",), lambda: (200, json.dumps(results_payload(), default=str).encode()), ttl=300)
                return self.send_shared(("results",), st_, body_, keep=300)
            if u.path == "/api/board":
                # one build + encoding shared by every member for BOARD_TTL s (2026-10-13 load test: 700 members at once
                # each rebuilt and encoded the whole board; the local test server refused half the connections meanwhile)
                bk_ = "prizepicks" if q.get("book") == "prizepicks" else "underdog"
                # lc-1 (letter_containment): a held market shows Lean, 0U and the banner - display only, BOARD untouched
                bkey_ = ("board", bk_, units_all.key())            # ua-1 changes the stakes in this body
                st_, body_ = shared(bkey_, lambda: (200, json.dumps(letter_containment.cs2_board(
                    with_ud_links(board_payload(bk_)) if PP_OPEN_LINK and bk_ == "underdog" else board_payload(bk_), _beside),
                    default=str).encode()), ttl=BOARD_TTL)
                return self.send_shared(bkey_, st_, body_)
            if u.path == "/admin":
                return self.admin(q)
            if u.path == "/admin/thunderpick.json" and self.authed(q.get("token")):
                # admin only, READ-ONLY (2026-10-13: a GET of this view never sends an upstream request - the old
                # ?probe= moved to /admin/thunderpick_probe): status, request audit, market registry, inventory, never
                # the key
                if q.get("compare") == "1":     # old source vs Thunderpick on identical saved inputs (no upstream call)
                    import market_odds
                    return self.send(200, _tp_redact(market_odds.compare(_tp_compare_rows())))
                if q.get("unmatched") == "1":   # coverage: current events that feed nothing, and why (no upstream call)
                    return self.send(200, _tp_redact(_tp_unmatched()))
                return self.send(200, _tp_redact(tp_admin_view(min(int(q["samples"]), 20) if (q.get("samples") or "").isdigit() else 3)))
            if u.path == "/admin/kalshi_esports_stats.json" and self.authed(q.get("token")):
                # kes-1 smoke view: Kalshi esports player-stat series discovery (public data; at most one discovery per 6 h through
                # kalshi.py's send gate; discovery only - feeds nothing)
                import kalshi_esports_stats
                if not kalshi_esports_stats.enabled():
                    return self.send(404, {"error": "not found"})
                return self.send(200, kalshi_esports_stats.status())
            if u.path == "/admin/tp_props.json" and self.authed(q.get("token")):
                # tp-props-1 smoke view (read-only, never an upstream request): player kill markets in the poller's latest answer,
                # how many became rows and why the rest did not
                import tp_props
                return self.send(200, _tp_redact(tp_props.admin()))
            if u.path == "/admin/thunderpick_probe" and self.authed(q.get("token")):
                # the explicit admin action: ONE controlled request through thunderpick's gateway (its persisted cooldown,
                # single in-flight lease and the one shared budget for all Thunderpick traffic decide whether it is sent)
                if q.get("path") not in ("cs2", "csgo"):
                    return self.send(400, {"error": "path must be cs2 or csgo"})
                return self.send(200, _tp_redact(tp_probe(q["path"])))
            if u.path == "/admin/moneylines_status" and self.authed(q.get("token")):
                try:
                    import ml_sides
                    q["_sides"] = ml_sides.status()
                except Exception as e:
                    q["_sides"] = {"error": str(e)[:80]}
                return self.send(200, moneylines_status())
            if u.path == "/admin/ml_store.json" and self.authed(q.get("token")):
                import ml_store                           # read-only: store state + alerts, or the bounded unified lookup
                return self.send(*ml_store.admin_lookup(q))
            if u.path == "/admin/ml_eval" and self.authed(q.get("token")):
                return self.send(200, ml_eval_admin(q.get("refresh") == "1"))
            if u.path == "/admin/ud_tails" and PP_OPEN_LINK and self.authed(q.get("token")):
                return self.send(200, admin_ud_tails_page(q.get("token")).encode(), "text/html; charset=utf-8",
                                 {"Cache-Control": "no-store"})
            if u.path == "/admin/slips.json" and self.authed(q.get("token")):
                return self.send(200, {"builder": slips.BUILDER_VERSION, "data_dir": str(DATA_DIR), "hltv_roles": roles.hltv_status(),
                                       "cs2_roles": cs2_roles.status(),
                                       "recommended": slips.read(slips.RECOMMENDED), "loaded": slips.read(slips.LOADED)})
            if u.path == "/admin/line_usual.json" and self.authed(q.get("token")) and os.environ.get("SCOUT_LINE_USUAL") == "1":
                import cs2_line_usual                     # lu-1 side store summary (cached ADMIN_TTL), coverage per pass and the
                return self.send(200, cs2_line_usual.admin_cached(), headers={"Cache-Control": "no-store"})   # background closing comparison
            if u.path == "/admin/expansion_watch.json" and self.authed(q.get("token")):
                import workspace_expansion                # soccer-collapse-1201: soccer / tennis board coverage drops (memory only)
                return self.send(200, workspace_expansion.watch_doc(), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/test_ns.json" and self.authed(q.get("token")):
                return self.send(200, smoke_ns_status())
            if u.path == "/admin/slip_batches.json" and self.authed(q.get("token")):
                return self.send(200, {"version": slip_batches.VERSION, "batches": slip_batches.read()})
            if u.path == "/admin/slip_audit.json" and self.authed(q.get("token")):
                # owner 2026-11-16 "go over every 4 man ever generated through scout": one read-only page (<= 200 slips) of one
                # source's n-pick slips, each leg settled from the pick log; never a full export (slip_audit.py)
                import slip_audit
                import slip_builder                       # imported where used (server.py has no module-level import)
                import workspace_api
                try:
                    return self.send(200, slip_audit.page(q.get("source") or "studio", q.get("n") or 4, q.get("offset") or 0,
                                                          q.get("limit") or slip_audit.LIMIT_MAX,
                                                          role=lambda nick, team: awp_role(nick, {}, None, team),
                                                          paths={"studio": slip_builder.DB_PATH, "workspace": workspace_api.data_dir() / "workspace.db",
                                                                 "recommended": slips.RECOMMENDED, "loaded": slips.LOADED, "batches": slip_batches.LOG,
                                                                 "autobuild": workspace_api.data_dir() / "autobuild_log.jsonl",
                                                                 "empty": workspace_api.data_dir() / "autobuild_empty.jsonl"},
                                                          settlers=workspace_api._sources()))
                except ValueError as e:
                    return self.send(400, {"error": str(e)})
            if u.path == "/admin/diagnostics.json" and self.authed(q.get("token")):
                import diagnostics                        # admin-only diagnostic dashboard (flags, never causes)
                # bounded pages, never the whole forecast history with inputs in memory (2026-10-21 audit 0)
                asked = time.time()
                with _DIAG_LOCK:
                    at = _DIAG.get("at")
                if q.get("fresh"):
                    diag_build(after=asked).join(DIAG_FRESH_WAIT_S)
                elif not at:
                    diag_build().join(DIAG_FIRST_WAIT_S)
                elif asked - at > DIAG_MAX_AGE_S:
                    diag_build()                          # this read gets the older copy with its age; the next one the new copy
                with _DIAG_LOCK:
                    data, at = _DIAG.get("data"), _DIAG.get("at")
                running = bool(_DIAG_BUILD.get("thread") and _DIAG_BUILD["thread"].is_alive())
                if not at:
                    since = int(time.time() - (_DIAG_BUILD.get("started") or time.time()))
                    return self.send(202, {"error": (f"Diagnostics are being built (started {since} s ago). Try again in a few minutes."
                                                     if running else f"Diagnostics build failed ({_DIAG_BUILD.get('error') or 'unknown'}). Try again."),
                                           "building": running})
                extra = {"cache_age_s": round(time.time() - at), "rebuilding": running,
                         **({"last_build_error": _DIAG_BUILD["error"]} if _DIAG_BUILD.get("error") else {})}
                if os.environ.get("SCOUT_CLOSING_LINES") == "1":
                    extra["closing_lines"] = closing_lines_status()
                return self.send(200, dict(data, map1_results=map1_results_status(), map_chance_check=map_chance_check_status(),
                                           letter_containment=letter_containment.snapshot(), chance_calibration=esports_cal.status(),
                                           dota_release=dota_release_status(), dota_estimates=dota_estimates_status(),
                                           cs2_start_gaps=cs2_start_gaps(), **extra))
            if u.path in ("/content-book", "/content-book.md"):
                # the video creator's content book (owner 2026-10-19): the 1,000-idea library + today's real lines, built
                # on every load from verified saved forecasts (posts.drafts). Admin token, or CONTENT_BOOK_KEY - a separate
                # read-only key for this page only (never the admin token). Unknown key = 404 (the page is not advertised).
                import hmac
                ck = os.environ.get("CONTENT_BOOK_KEY") or ""
                if not (self.authed(q.get("token")) or (ck and token_eq(q.get("key"), ck))):
                    return self.send(404, {"error": "not found"})
                import content_book
                if u.path.endswith(".md"):
                    return self.send(200, content_book.markdown().encode(), "text/markdown; charset=utf-8",
                                     {"Content-Disposition": 'attachment; filename="1time-content-book.md"'})
                st_, body_ = shared(("content_book", units_all.key()), lambda: (200, content_book_page().encode()), ttl=60)
                return self.send(st_, body_, "text/html; charset=utf-8")
            if u.path == "/admin/self_audit.json" and self.authed(q.get("token")):   # sa-1221: holds + last run, owner only
                return self.send(200, dict(__import__("self_audit").status(), every_prop=__import__("grade_every").state(),
                                           price_rows=__import__("supplemental_quotes").state(),
                                           app_lists=__import__("workspace_listings").state(),
                                           boards_ready=__import__("workspace_ready").state(sys.modules[__name__]),
                                           leagues_ready=__import__("league_ready").state(),
                                           start=__import__("start_order").state()),
                                 headers={"Cache-Control": "no-store"})
            if u.path in ("/admin/watch", "/admin/watch.json") and self.authed(q.get("token")):   # sw-1: the owner's status page
                import site_watch
                doc_ = site_watch.status(time.time() - STATS["since"])
                if u.path.endswith(".json"):
                    return self.send(200, doc_, headers={"Cache-Control": "no-store"})
                return self.send(200, __import__("site_watch_page").page(doc_), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            if u.path == "/admin/diagnostics" and self.authed(q.get("token")):
                return self.send(200, (WEB / "diagnostics.html").read_bytes(), "text/html; charset=utf-8")
            if u.path in ("/admin/coverage", "/admin/coverage.json") and self.authed(q.get("token")):
                import admin_coverage                     # SCOUT_ADMIN_COVERAGE (default off): health of every source
                if not admin_coverage.enabled():
                    return self.send(404, {"error": "not found"})
                st_, body_ = admin_coverage.shared(sys.modules[__name__])
                if u.path.endswith(".json"):
                    return self.send(st_, body_, "application/json", {"Cache-Control": "no-store"})
                return self.send(200, admin_coverage.page(json.loads(body_)).encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            if u.path in ("/admin/alerts_dryrun", "/admin/alerts_dryrun.json") and self.authed(q.get("token")):
                import admin_coverage, workspace_alerts, workspace_api   # read-only: nothing is written or sent
                doc = workspace_alerts.preview(workspace_api.data_dir(), workspace_api.store().get_state,
                                               workspace_alerts.live_rows(sys.modules[__name__]))
                if u.path.endswith(".json"):
                    return self.send(200, doc, headers={"Cache-Control": "no-store"})
                return self.send(200, admin_coverage.dryrun_page(doc).encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            if (u.path == "/admin/tour_steps.json" and os.environ.get("SCOUT_WB_POLISH", "").strip() == "1"
                    and self.authed(q.get("token"))):     # changelog-bell-1220: page-tour counts + board drops; off = unknown route
                import bell_feed
                return self.send(200, bell_feed.admin_doc(days=qint(q, "days", 30, 1, 120)), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/memprof.json" and self.authed(q.get("token")):
                return self.send(200, memprof(q.get("action") or "report"))
            if u.path == "/admin/line_timing.json" and self.authed(q.get("token")):   # ct-1204: card build step timings (memory only)
                return self.send(200, __import__("workspace_api").line_timing(), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/lol" and self.authed(q.get("token")):    # admin LoL board / match tables / cards (not released)
                return self.send(200, (WEB / "lol_admin.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/admin/workload-evidence.json":
                if not self.authed(None):
                    return self.send(403, {"error": "admin_only"})
                from forecast_feedback.workload_evidence import response
                sport = q.get("sport")
                if sport == "cs2":
                    folder = Path(picklog.DB).parent
                elif sport == "lol":
                    # Read only the worker's exported files. Keep its runtime isolated.
                    folder = Path(os.environ.get("LOL_CENTER_DB") or LOL_CENTER / "lol.db").parent
                elif sport == "dota":
                    import dota_capture
                    folder = dota_capture.journal_dir()
                else:
                    return self.send(400, {"error": "unknown_sport"})
                status, body = response(folder, sport, q)
                return self.send(status, body, headers={"Cache-Control": "no-store"})
            if u.path == "/admin/grading-quality.json" and self.authed(None):
                from forecast_feedback.quality import response
                source = q.get("sport")
                root = {"cs2": Path(DATA_DIR) / ".cache", "lol": LOL_CENTER}.get(source)
                if source == "dota":
                    import dota_capture
                    root = dota_capture.journal_dir()
                if not root:
                    return self.send(400, {"error":"unknown_sport"}, headers={"Cache-Control":"no-store"})
                status, doc = response(root, source, q)
                return self.send(status, doc, headers={"Cache-Control":"no-store"})
            if u.path == "/admin/switches.json" and self.authed(None):      # this service's default switches, on / off only
                return self.send(200, scout_flags.effective(scout_flags.WEB), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/apple_check.json" and self.authed(None):   # does a signed message of Apple reach us; ?ask=Sandbox|Production has one sent
                if smoke_ns.active() or self.load_test():
                    return self.send(403, {"error": "unavailable"})
                import apple_purchase
                status, doc = apple_purchase.check(q.get("ask"), q.get("status"))
                return self.send(status, doc, headers={"Cache-Control": "private, no-store"})
            if u.path == "/admin/genie_ai.json" and self.authed(q.get("token")):    # is the Genie's question reader working; ?probe=1 asks once
                import genie_ai
                import workspace_api
                return self.send(200, genie_ai.admin(workspace_api.data_dir(), probe=q.get("probe") == "1"), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/grading-runtime.json" and self.authed(None):
                import grading_runtime
                return self.send(200, grading_runtime.inspect(dota_release_status, LOL_CENTER), headers={"Cache-Control":"no-store"})
            if u.path == "/admin/dota/release.json" and self.authed(q.get("token")):
                # dr-1209 owner tools: the release-check run (state, last output) and the saved DOTA-REL-1 summary
                return self.send(200, {"run": __import__("dota_release_run").status(), "latest": dota_release_status()},
                                 headers={"Cache-Control": "no-store"})
            if u.path == "/admin/dota/cal_legs.json" and self.authed(q.get("token")):
                # DOTA-CAL-1 owner tools: the legs-export run state and the saved settled legs (read-only file, <= 8 MB)
                import dota_cal_run
                return self.send(200, {"run": dota_cal_run.status(), "saved": dota_cal_run.saved()},
                                 headers={"Cache-Control": "no-store"})
            if u.path == "/admin/dota/offer-trace.json" and self.authed(q.get("token")):
                import dota_offer_trace
                return self.send(200, dota_offer_trace.admin(), headers={"Cache-Control": "no-store"})
            if u.path == "/admin/dota/capture.json" and self.authed(q.get("token")):
                # owner tools: Dota line capture / forecast worker health (counts and timings only; never on member pages)
                return self.send(200, __import__("dota_forecast_worker").admin_status(), headers={"Cache-Control": "no-store"})
            if (u.path == "/admin/lol.json" or u.path.startswith("/admin/lol/")) and self.authed(q.get("token")):
                return self.send(200, lol_center_admin(u.path, q))     # LoL data center (backend only, not released)
            if (u.path in ("/admin/learning", "/admin/learning.json") or u.path.startswith("/admin/learning/")) and self.authed(q.get("token")):
                # continuous measurement dashboard (shadow; never changes a grade); one cycle at a time (#18)
                return self.send(*learning_http(u.path, q))
            if u.path == "/admin/comparison_audit" and self.authed(q.get("token")):
                # ONE cohort at ONE timestamp: every Underdog offer now, and for every graded board line whether the
                # comparison finds its own offer (by id / name) or why not
                ub = underdog.board(); rows = ub["rows"]; idm = ud_id_map(rows)
                out = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "board_fetched": ub.get("at"),
                       "underdog_offers": len(rows), "standard": sum(not r["alt"] for r in rows), "alternate": sum(bool(r["alt"]) for r in rows),
                       "graded_lines": 0, "missing_player_id": 0, "missing_match": 0, "matched_by_id": 0, "matched_by_name": 0,
                       "not_matched": 0, "rejected_reasons": {}, "examples": []}
                for r in rows:
                    gb = BOARD.get(r["id"]) or {}
                    if r["alt"] or not gb.get("side"):
                        continue
                    out["graded_lines"] += 1
                    if not gb.get("player_id"):
                        out["missing_player_id"] += 1
                    if not gb.get("match_start"):
                        out["missing_match"] += 1
                    res_ = {"grade": {"prop": r["prop"], "scope": r.get("scope") or "12"},
                            "player_block": {"player": {"nick": gb.get("nick") or r["player"], "id": gb.get("player_id")}, "playing_for": gb.get("team_name")},
                            "next_match": {"start": gb.get("match_start"), "opponent": gb.get("opp_name")}}
                    offers, rej = comparison.match_offers(res_, rows, id_map=idm)
                    own = next((o for o in offers if o["id"] == r["id"]), None)
                    if own:
                        out["matched_by_" + own["identity"]] += 1
                    else:
                        out["not_matched"] += 1
                        why = [x[1] for x in rej if x[0] == r["line"]] or ["no offer found (name / id)"]
                        k = why[0].split(" (")[0]
                        out["rejected_reasons"][k] = out["rejected_reasons"].get(k, 0) + 1
                        if len(out["examples"]) < 15:
                            out["examples"].append({"player": r["player"], "line": r["line"], "prop": r["prop"], "why": why[0]})
                return self.send(200, out)
            if u.path == "/admin/comparisons.json" and self.authed(q.get("token")):
                # streamed: only the last n lines are ever held (2026-10-26 audit: the whole file was read per call and
                # ?last= had no ceiling)
                n = qint(q, "last", 500, 1, 5000)
                tail, total = collections.deque(maxlen=n), 0
                try:
                    with open(comparison.snapshot_path(), encoding="utf-8") as f:
                        for x in f:
                            total += 1
                            tail.append(x)
                except OSError:
                    pass
                return self.send(200, {"version": comparison.VERSION, "total": total, "sources": comparison.SOURCES,
                                       "stats": dict(comparison.STATS, disk_floor_mb=comparison.DISK_FLOOR_MB),
                                       "snapshots": [json.loads(x) for x in tail if x.strip()]})
            if u.path == "/admin/slip_batch_results.json" and self.authed(q.get("token")):
                new = slip_batches.settle_all(slip_batches.leg_result_from_picks(picklog.settlement_rows()))
                return self.send(200, {"version": slip_batches.VERSION, "new": len(new), "results": slip_batches.results(),
                                       "payout_note": "standard 3x/6x/10x and x Underdog multipliers are ASSUMPTIONS, not real entries"})
            if u.path == "/admin/forecasts.json" and self.authed(q.get("token")):
                # capped at one page's worth (2026-10-21 audit 0: no ?last= loaded the whole history, with inputs too);
                # the full history is /admin/forecasts_page.json
                cap = picklog.PAGE_MAX[bool(q.get("inputs"))]
                last = min(int(q["last"]), cap) if (q.get("last") or "").isdigit() and int(q["last"]) > 0 else cap
                return self.send(200, {"forecasts": picklog.export_forecasts(inputs=bool(q.get("inputs")), last=last),
                                       "last": last, "capped_at": cap, "full_history": "/admin/forecasts_page.json"})
            if u.path == "/admin/forecasts_page.json" and self.authed(q.get("token")):
                # bounded, cursor-paginated export (the unbounded one above restarted production on 2026-10-14)
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                return self.send(200, picklog.forecasts_page(after_id=num("after") or 0, cutoff_id=num("cutoff"),
                                                             limit=num("limit"), inputs=q.get("inputs") == "1" and q.get('compact')!='1', compact=q.get('compact')=='1'))
            if u.path == "/admin/rule_pending.json" and self.authed(q.get("token")):
                # 2026-10-23 closeout: open picks held pending by an unpublished platform rule (bounded page, read-only)
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                return self.send(200, picklog.rule_pending_page(after_id=num("after") or 0, limit=num("limit")))
            if u.path == "/admin/unresolved.json" and self.authed(q.get("token")):
                # audit 2026-11-28: open picks past picklog.UNRESOLVED_AFTER_D (bounded page, read-only)
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                if q.get("view") == "lag":
                    # fix-cs2-1220 DEF-4: last complete report or 202 pending with the reason, never a bare 503
                    from forecast_feedback import lag_summary
                    return self.send(*lag_summary.serve(Path(picklog.DB)))
                return self.send(200, picklog.unresolved_page(after_id=num("after") or 0, limit=num("limit")))
            if u.path == "/admin/ev_log.json" and self.authed(q.get("token")):
                # owner 2026-11-12: the record of what Best prices / Price check / the both-sides list showed (workspace_ev_log).
                # No day = the file index, counters and the book family / settlement tables; tool + day = one bounded page.
                import workspace_ev_log
                if not q.get("day"):
                    import workspace_ev
                    return self.send(200, dict(workspace_ev_log.status(), book_rules=workspace_ev.rules_table()))
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                return self.send(200, workspace_ev_log.page(q.get("tool"), q.get("day"), after=num("after") or 0, limit=num("limit") or 200))
            if u.path == "/admin/post_drafts.json" and self.authed(q.get("token")):
                # publication drafts built ONLY from saved board forecasts of lines offered now (posts.py, owner 2026-10-16)
                import posts
                bk_ = "prizepicks" if q.get("book") == "prizepicks" else "underdog"
                out = posts.drafts(board_payload(bk_)["rows"], bk_, picklog.DB, min_grade=q.get("min") or "B-", lines=_beside)
                try:                                            # the grader's own record at real offered lines (P1)
                    import learning
                    pr_ = ((learning.dashboard().get("scorecard") or {}).get("product") or {})
                    # a P1 diagnostic population (every logged row), NOT the public record: labelled so, and its all-rows match count
                    # named as such (the bare "matches" beside recommended.matches read as two counts of one thing)
                    out["grader_record_at_real_lines"] = {
                        "label": ("P1 diagnostic: every logged row, including BO3.gg-route rows hidden from members (rec-b1) and Map 1 "
                                  "before its hold lifts. Not the public record; a post quotes public_record below."),
                        "recommended": pr_.get("recommended"), "units": pr_.get("units"), "matches_all_rows": pr_.get("matches")}
                except Exception:
                    out["grader_record_at_real_lines"] = None
                try:                                            # the public record members see: /api/record's own shared answer
                    import landing_v3                           # (same key and single flight; no extra build per request)
                    st_, body_ = shared(landing_v3.record_key("cs2"), landing_v3._record_compute(sys.modules[__name__], "cs2"), ttl=300)
                    t_ = (json.loads(body_).get("totals") or {}) if st_ == 200 else None
                    out["public_record"] = ({k: t_.get(k) for k in ("wins", "losses", "pushes", "picks", "observed", "ci", "matches")}
                                            if t_ else None)
                except Exception:
                    out["public_record"] = None
                return self.send(200, out)
            if u.path == "/admin/fh1.json" and self.authed(q.get("token")):
                # fh-1 shadow (perf_shadow): status + a bounded page of its records; replay=1 re-runs a page from saved inputs
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                if q.get("replay") == "1":
                    return self.send(200, picklog.shadow_replay_check(after_id=num("after") or 0, limit=num("limit") or 100))
                return self.send(200, {"status": perf_shadow.status(),
                                       "page": picklog.shadow_page(after_id=num("after") or 0, cutoff_id=num("cutoff"),
                                                                   limit=num("limit"), inputs=q.get("inputs") == "1")})
            if u.path == "/admin/picks.json" and self.authed(q.get("token")):
                # bounded keyset pages (2026-10-26 audit: the whole pick log, factors included, in one response); page
                # with ?after=<next_after>&cutoff=<cutoff_id> until done
                num = lambda k: int(q[k]) if (q.get(k) or "").isdigit() else None
                return self.send(200, picklog.picks_page(after_id=num("after") or 0, cutoff_id=num("cutoff"), limit=num("limit")))
            if u.path == "/admin/mark_tests" and self.authed(q.get("token")):
                ids = [int(x) for x in (q.get("ids") or "").split(",") if x.strip().isdigit()]
                picklog.mark_tests(ids)
                return self.send(200, {"marked": len(ids), "pushes_fixed": picklog.resettle_pushes()})
            if u.path == "/admin/plans.json" and self.authed(q.get("token")):
                # owner 2026-11-30: the plan registry the site prints; ?check=1 compares it with Whop's plan API (admin only, one
                # check at a time, bounded timeout, no retry; never on a visitor request)
                return self.send(200, plans_admin(q.get("check") == "1"))
            if u.path == "/admin/landing_funnel.json" and self.authed(q.get("token")):
                # lf-1222: daily totals of the /start page's own events (views, taps, Join clicks by position and plan). Totals only
                import landing_funnel
                return self.send(200, landing_funnel.admin_view())
            if u.path == "/admin/community.json" and self.authed(q.get("token")):
                # community-1223: counts and the slips members reported (no member ids); the owner removes and restores in the app
                import community_slips
                return self.send(200, community_slips.admin())
            if u.path == "/admin/whop_check" and self.authed(q.get("token")):
                # read-only health of the member gate for NEW and existing members (no names, emails or tokens returned)
                import requests as _rq
                H_ = {"Authorization": f"Bearer {os.environ.get('WHOP_API_KEY', '')}"}
                out = {"enabled": whop_auth.enabled(), "client_id_set": bool(os.environ.get("WHOP_CLIENT_ID")),
                       "api_key_set": bool(os.environ.get("WHOP_API_KEY")), "secret_set": bool(os.environ.get("WHOP_CLIENT_SECRET")),
                       "session_secret_set": bool(os.environ.get("SESSION_SECRET")), "products": whop_auth.products(),
                       "paid_plans": sorted(whop_auth.paid_plans()), "callback": whop_auth.public_url() + "/auth/callback",
                       "join_url": whop_auth.upgrade_url(), "recent_errors": whop_auth.LAST_ERRORS[-5:], "plans": {}}
                try:                                    # the user_id filter must really filter
                    r = _rq.get(whop_auth.MEMBERSHIPS, params={"user_id": "user_doesnotexist0000", "first": 5}, headers=H_, timeout=20)
                    out["fake_user_rows"] = len(r.json().get("data") or []) if r.status_code == 200 else f"HTTP {r.status_code}"
                except Exception as e:
                    out["fake_user_rows"] = type(e).__name__
                try:
                    j = _rq.get(whop_auth.JOIN_URL, timeout=20, allow_redirects=True)
                    out["join_url_status"] = j.status_code
                except Exception as e:
                    out["join_url_status"] = type(e).__name__
                sample_user = None
                for plan in sorted(whop_auth.paid_plans()):
                    st = {}
                    try:
                        r = _rq.get(whop_auth.MEMBERSHIPS, params={"plan_id": plan, "first": qint(q, "n", 10, 1, 100)}, headers=H_, timeout=20)
                        if r.status_code != 200:
                            out["plans"][plan] = f"HTTP {r.status_code}: {whop_auth._why(r)}"; continue
                        for m in r.json().get("data") or []:
                            uid = whop_auth._row_user(m)
                            sample_user = sample_user or uid
                            live = m.get("status") in whop_auth.LIVE_STATUSES or (plan == whop_auth.LIFETIME_PLAN and m.get("status") == "completed")
                            allowed = whop_auth.has_access(uid, force=True) if uid else None
                            k = f"{m.get('status')}: {'allowed' if allowed else 'denied'}"
                            st[k] = st.get(k, 0) + 1
                            if live and not allowed:
                                st["LIVE BUT DENIED"] = st.get("LIVE BUT DENIED", 0) + 1
                    except Exception as e:
                        st = {"error": type(e).__name__}
                    out["plans"][plan] = st
                if sample_user:                         # a real member's lookup returns only that member's rows
                    try:
                        r = _rq.get(whop_auth.MEMBERSHIPS, params={"user_id": sample_user, "first": 50}, headers=H_, timeout=20)
                        rows = r.json().get("data") or []
                        out["one_user_rows"] = len(rows)
                        out["one_user_other_rows"] = sum(1 for m in rows if whop_auth._row_user(m) != sample_user)
                    except Exception as e:
                        out["one_user_rows"] = type(e).__name__
                return self.send(200, out)
            if u.path == "/admin/whop_plan" and self.authed(q.get("token")) and whop_auth.enabled():
                # private: members on one plan and whether the grader lets each in (Whop read-only)
                import requests as _rq
                r = _rq.get(whop_auth.MEMBERSHIPS, timeout=20,
                            params={"plan_id": q.get("plan", ""), "first": qint(q, "n", 15, 1, 100)},
                            headers={"Authorization": f"Bearer {os.environ.get('WHOP_API_KEY', '')}"})
                if r.status_code != 200:
                    return self.send(200, {"whop_status": r.status_code, "whop_error": whop_auth._why(r)})
                rows = []
                for m in r.json().get("data") or []:
                    uid = m.get("user_id")
                    rows.append({"membership": m.get("id"), "status": m.get("status"), "plan": m.get("plan_id"),
                                 "product": m.get("product_id"),
                                 "grader_allows": whop_auth.has_access(uid, force=True) if uid else None})
                return self.send(200, {"plan": q.get("plan"), "memberships": rows})
            if u.path == "/admin/pp_history" and self.authed(q.get("token")):
                # every PrizePicks line Grader observed: openings, moves, provider-id changes, removals (prizepicks.py)
                ev = prizepicks.history(q.get("market") or None, qint(q, "limit", 500, 1, 5000))
                b = prizepicks.board()
                return self.send(200, {"feed": {k: b.get(k) for k in ("state", "at", "checked_at", "lines", "error", "ingested_at", "source")},
                                       "ingests": prizepicks.ingests(), "events": ev,
                                       "counts": dict(collections.Counter(e.get("event") for e in ev))})
            if u.path == "/admin/namesakes" and self.authed(q.get("token")):
                # read-only: every board player with 2+ HLTV players of the same name - which one the projection uses and why
                import hltv
                rows_ = board_payload()["rows"] + board_payload("prizepicks")["rows"]
                seen_, out = set(), []
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        for r in rows_:
                            nick, team = r.get("nick") or r.get("player"), r.get("team_name") or r.get("team")
                            k = (hltv._norm(nick), hltv._norm(team))
                            if k in seen_:
                                continue
                            seen_.add(k)
                            cur.execute("""SELECT ps.playerid, string_agg(DISTINCT t.name, ', '), count(*), max(mo.date)
                                           FROM players p JOIN player_stats ps USING (playerid) JOIN teams t ON t.teamid = ps.teamid
                                           JOIN match_overview mo ON mo.matchid = ps.matchid
                                           WHERE lower(regexp_replace(p.name, '[^a-zA-Z0-9]', '', 'g')) = %s GROUP BY ps.playerid""",
                                        (hltv._norm(nick),))
                            cands = cur.fetchall()
                            if len(cands) < 2:
                                continue
                            chosen = hltv._player_ids(cur, nick, team)
                            variants = hltv.team_name_variants(team)
                            out.append({"player": nick, "team": team, "chosen": chosen[0] if chosen else None,
                                        "team_matched": any(hltv._norm(x) in variants for c in cands for x in str(c[1]).split(", ") if c[0] == (chosen[0] if chosen else None)),
                                        "candidates": [{"id": c[0], "teams": c[1], "rows": c[2], "last": str(c[3])} for c in cands]})
                finally:
                    con.close()
                return self.send(200, {"board_players_with_namesakes": len(out), "guessed_without_team_match": sum(1 for o in out if not o["team_matched"]), "rows": out})
            if u.path == "/admin/hltv_status" and self.authed(q.get("token")):
                return self.send(200, _hltv_status())      # database host (name only), breaker, last error, pool
            if u.path == "/admin/prop_feed" and self.authed(q.get("token")):
                # read-only look at the scraper's props tables (PrizePicks receiver): status, volume, freshness, samples
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        def rows(sql, args=None):
                            cur.execute(sql, args)
                            cols = [c[0] for c in cur.description]
                            return [dict(zip(cols, [str(v) if v is not None else None for v in r])) for r in cur.fetchall()]
                        out = {"status": rows("SELECT * FROM prop_status ORDER BY book"),
                               "counts": rows("""SELECT book, maps, market, odds_type, count(*) n, min(start_time) first_start, max(start_time) last_start,
                                                 min(updated_at) oldest_update, max(updated_at) newest_update, sum((moves > 0)::int) moved,
                                                 sum((higher IS NOT NULL)::int) with_higher
                                          FROM prop_lines GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4"""),
                               "upcoming": rows("""SELECT book, count(*) n, sum((updated_at >= now() - interval '90 minutes')::int) seen_90min
                                            FROM prop_lines WHERE start_time > now() GROUP BY 1"""),
                               "sample": rows("""SELECT * FROM prop_lines WHERE book = %s AND start_time > now() ORDER BY start_time, player LIMIT %s""",
                                              (q.get("book") or "prizepicks", qint(q, "n", 12, 1, 500))),
                               "grades_columns": rows("""SELECT column_name, data_type FROM information_schema.columns
                                                  WHERE table_name = 'prop_grades' ORDER BY ordinal_position"""),
                               "grades_sample": rows("SELECT * FROM prop_grades ORDER BY 1 DESC LIMIT 3")}
                        return self.send(200, out)
                finally:
                    con.close()
            if u.path == "/admin/hltv_schema" and self.authed(q.get("token")):
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("""SELECT table_name, string_agg(column_name || ':' || data_type, ', ' ORDER BY ordinal_position)
                                       FROM information_schema.columns WHERE table_schema = 'public'
                                       GROUP BY table_name ORDER BY table_name""")
                        return self.send(200, {"tables": {t: c for t, c in cur.fetchall()}})
                finally:
                    con.close()
            if u.path == "/admin/disk" and self.authed(q.get("token")):
                # private: what takes space on the volume (bytes vs blocks actually allocated)
                rows = {}
                for p in Path(DATA_DIR).rglob("*"):
                    try:
                        if p.is_file():
                            st = p.stat()
                            top = p.relative_to(DATA_DIR).parts
                            k = "/".join(top[:2]) if len(top) > 2 else top[0]
                            r = rows.setdefault(k, [0, 0, 0])
                            r[0] += 1; r[1] += st.st_size; r[2] += getattr(st, "st_blocks", 0) * 512
                    except OSError:
                        pass
                du = shutil.disk_usage(DATA_DIR)
                return self.send(200, {"dir": str(DATA_DIR), "total_mb": round(du.total / 1e6), "used_mb": round(du.used / 1e6),
                                       "parts": sorted(({"path": k, "files": a, "mb": round(b / 1e6, 1), "on_disk_mb": round(c / 1e6, 1)}
                                                        for k, (a, b, c) in rows.items()), key=lambda x: -x["on_disk_mb"])[:40]})
            if u.path == "/admin/hltv_match" and self.authed(q.get("token")):
                # private, read-only: a team's HLTV matches on a date + the stored raw page (inspection)
                import gzip as _gz, hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("""SELECT DISTINCT mo.matchid, mo.event, mo.date FROM match_overview mo
                                       JOIN matches m USING (matchid) JOIN teams t ON t.teamid = m.teamid
                                       WHERE lower(t.name) = lower(%s) AND mo.date = %s ORDER BY mo.matchid""",
                                    (q.get("team", ""), q.get("date", "")))
                        rows = [{"matchid": a, "event": b, "date": str(c)} for a, b, c in cur.fetchall()]
                        for r in rows:
                            cur.execute("SELECT url, html_gz FROM raw_pages WHERE matchid = %s", (r["matchid"],))
                            pg = cur.fetchall()
                            r["pages"] = [{"url": u_, "html": _gz.decompress(bytes(h)).decode("utf-8", "replace")
                                           if q.get("html") else None, "bytes": len(h or b"")} for u_, h in pg]
                        return self.send(200, {"matches": rows})
                finally:
                    con.close()
            if u.path == "/admin/settle_2399658.json" and self.authed(q.get("token")):
                # settle-2399658: the one-time job's record (or a read-only dry run before it has finished)
                return self.send(200, __import__("settle_2399658").report())
            if u.path == "/admin/recheck_hltv" and self.authed(q.get("token")):
                changed = picklog.recheck_with_hltv()
                return self.send(200, {"changed": sum(1 for x in changed if not x.get("review")),
                                       "review": sum(1 for x in changed if x.get("review")), "rows": changed})
            if u.path == "/admin/ud_moves" and self.authed(q.get("token")):
                import sqlite3
                db = BOARD_FILE.parent / "ud_moves.db"
                if not db.exists():
                    return self.send(200, {"rows": []})
                # bounded pages (2026-10-26 audit: ?since= with no end returned the whole table): rows in insertion order,
                # page on with ?after=<next_after>; done = nothing more after this page
                lim_, aft_ = qint(q, "limit", 5000, 1, 5000), qint(q, "after", 0, 0)
                import sqlite_ro                 # escaped read-only file URI (finding E)
                con = sqlite_ro.ro_connect(db, timeout=10)
                try:
                    got = con.execute("SELECT rowid, * FROM moves WHERE at >= ? AND rowid > ? ORDER BY rowid LIMIT ?",
                                      (q.get("since", ""), aft_, lim_)).fetchall()
                finally:
                    con.close()
                return self.send(200, {"rows": [list(r[1:]) for r in got], "next_after": got[-1][0] if got else aft_,
                                       "done": len(got) < lim_, "limit": lim_})
            if u.path == "/admin/hltv_env_rows" and self.authed(q.get("token")):
                # private analysis: every player-map since `since` with LAN / online (match_overview.lan)
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 120000")
                        cur.execute("""SELECT p.name, t.name, mo.date::text, mo.lan, mo.event, mo.matchid, ps.k, own.score + opp.score
                                       FROM player_stats ps JOIN players p USING (playerid) JOIN teams t ON t.teamid = ps.teamid
                                       JOIN match_overview mo ON mo.matchid = ps.matchid
                                       JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
                                       JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
                                       JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
                                       WHERE ps.sideid = 0 AND mo.date >= %s""", (q.get("since", "2025-09-01"),))
                        rows = cur.fetchall()
                finally:
                    con.close()
                return self.send(200, {"rows": rows})
            if u.path == "/admin/hltv_hs_rows" and self.authed(q.get("token")):
                # private analysis: every player-map with kills, headshots, rounds and the map (played maps only)
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 120000")
                        cur.execute("""SELECT mo.date::text, ps.playerid, mp.name, ps.k, h.hs, own.score + opp.score, mo.matchid
                                       FROM player_stats ps JOIN match_overview mo ON mo.matchid = ps.matchid
                                       JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
                                       JOIN maps mp ON mp.mapid = ps.mapid
                                       JOIN map_headshots h ON h.mapstatsid = mm.mapstatsid AND h.playerid = ps.playerid
                                       JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
                                       JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
                                       WHERE ps.sideid = 0 AND h.hs IS NOT NULL AND mo.date >= %s""", (q.get("since", "2025-09-01"),))
                        rows = cur.fetchall()
                finally:
                    con.close()
                return self.send(200, {"rows": rows})
            if u.path == "/admin/hltv_team_maps" and self.authed(q.get("token")):
                # private analysis: every map since `since` - date, event, number, map, both teams + scores
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 60000")
                        cur.execute("""SELECT mo.matchid, mo.date::text, mo.event, mm.number, mp.name, t1.name, a.score,
                                              t2.name, b.score
                                       FROM match_maps mm JOIN match_overview mo USING (matchid) JOIN maps mp ON mp.mapid = mm.mapid
                                       JOIN matches a ON a.matchid = mm.matchid AND a.mapid = mm.mapid AND a.sideid = 0
                                       JOIN matches b ON b.matchid = mm.matchid AND b.mapid = mm.mapid AND b.sideid = 0
                                                      AND b.teamid > a.teamid
                                       JOIN teams t1 ON t1.teamid = a.teamid JOIN teams t2 ON t2.teamid = b.teamid
                                       WHERE mo.date >= %s ORDER BY mo.date, mo.matchid, mm.number""",
                                    (q.get("since", "2025-09-01"),))
                        rows = cur.fetchall()
                finally:
                    con.close()
                return self.send(200, {"rows": rows})
            if u.path == "/admin/hltv_rank_rows" and self.authed(q.get("token")):
                # private analysis: every player-map (total side) with both teams' VRS rank at the time
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 60000")
                        cur.execute("""
                            SELECT mo.matchid, mo.date::text, ps.playerid, ps.teamid, opp.teamid, ps.mapid, ps.k,
                                   own.score, opp.score, mm.number,
                                   (SELECT rank FROM team_rankings tr WHERE tr.teamid = ps.teamid ORDER BY abs(tr.date - mo.date) LIMIT 1),
                                   (SELECT rank FROM team_rankings tr WHERE tr.teamid = opp.teamid ORDER BY abs(tr.date - mo.date) LIMIT 1)
                            FROM player_stats ps
                            JOIN match_overview mo USING (matchid)
                            JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
                            JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
                            LEFT JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
                            WHERE ps.sideid = 0 AND ps.mapid <> 0 AND mo.date >= current_date - %s""", (qint(q, "days", 120, 1, 3650),))
                        rows = cur.fetchall()
                    return self.send(200, {"rows": rows})
                finally:
                    con.close()
            if u.path == "/admin/hltv_player_opps" and self.authed(q.get("token")):
                # private: a player's HLTV opponents (12 months) with their latest rank
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("""SELECT p.playerid, p.name, count(*) FROM players p JOIN player_stats ps USING (playerid)
                                       WHERE lower(regexp_replace(p.name, '[^a-zA-Z0-9]', '', 'g')) = %s GROUP BY 1, 2""",
                                    (hltv._norm(q.get("nick")),))
                        cands = cur.fetchall()
                        ids = hltv._player_ids(cur, q.get("nick"), q.get("team"))
                        cur.execute("""WITH ranks AS (SELECT DISTINCT ON (teamid) teamid, rank FROM team_rankings ORDER BY teamid, date DESC)
                                       SELECT t2.name, rk.rank, count(*), min(mo.date)::text, max(mo.date)::text
                                       FROM player_stats ps JOIN match_overview mo USING (matchid)
                                       JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
                                       JOIN teams t2 ON t2.teamid = opp.teamid LEFT JOIN ranks rk ON rk.teamid = opp.teamid
                                       WHERE ps.playerid = ANY(%s) AND ps.sideid = 0 AND ps.mapid <> 0
                                       GROUP BY 1, 2 ORDER BY 2 NULLS LAST""", (ids,))
                        opps = cur.fetchall()
                        cur.execute("SELECT min(date)::text, max(date)::text, count(*) FROM match_overview")
                        span = cur.fetchone()
                    return self.send(200, {"candidates": cands, "ids_used": ids, "opponents": opps, "db_span": span})
                finally:
                    con.close()
            if u.path == "/admin/hltv_counts" and self.authed(q.get("token")):
                # bug sweep 2026-11-06 #24: was a second /admin/hltv_status branch, never reached (the breaker/pool
                # status answers that path first) - the HLTV DB coverage counts now have their own path
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        out = {}
                        for lab, sql in (
                            ("matches_45d", "SELECT count(*) FROM match_overview WHERE date >= current_date - 45"),
                            ("matches_7d", "SELECT count(*) FROM match_overview WHERE date >= current_date - 7"),
                            ("maps_45d", "SELECT count(*) FROM match_maps mm JOIN match_overview mo USING (matchid) WHERE mo.date >= current_date - 45"),
                            ("maps_with_hs_45d", "SELECT count(DISTINCT h.mapstatsid) FROM map_headshots h JOIN match_overview mo USING (matchid) WHERE mo.date >= current_date - 45"),
                            ("maps_with_hs_7d", "SELECT count(DISTINCT h.mapstatsid) FROM map_headshots h JOIN match_overview mo USING (matchid) WHERE mo.date >= current_date - 7"),
                            ("maps_7d", "SELECT count(*) FROM match_maps mm JOIN match_overview mo USING (matchid) WHERE mo.date >= current_date - 7"),
                            ("hs_failures", "SELECT count(*) FROM mapstats_status"),
                            ("teams", "SELECT count(*) FROM teams"),
                            ("newest_match", "SELECT max(date)::text FROM match_overview")):
                            try:
                                cur.execute(sql); out[lab] = cur.fetchone()[0]
                            except Exception as e:
                                con.rollback() if not con.autocommit else None
                                out[lab] = f"error: {str(e)[:80]}"
                        cur.execute("SELECT last_error, count(*) FROM mapstats_status GROUP BY 1 ORDER BY 2 DESC LIMIT 3")
                        out["hs_failure_reasons"] = cur.fetchall()
                        return self.send(200, out)
                finally:
                    con.close()
            if u.path == "/admin/veto.json" and self.authed(q.get("token")):
                # veto-1 serving: status | records (paged, <= 200) | score (prospective, cached 10 min) | store | rebuild
                import veto_serve
                return self.send(200, veto_serve.admin(q))
            if u.path == "/admin/veto_backtest" and self.authed(q.get("token")):
                import hltv
                return self.send(200, hltv.veto_backtest(qint(q, "days", 30, 1, 365), qint(q, "limit", 250, 1, 2000)))
            if u.path == "/admin/hltv_maps" and self.authed(q.get("token")):
                import hltv
                items = json.loads(q.get("items") or "[]")[:80]      # [[nick, team, day], ...]
                out = []
                for n, t, dday in items:
                    try:
                        out.append({"nick": n, "team": t, "day": dday, "maps": hltv.match_maps_detail(n, t, dday)})
                    except Exception as e:
                        out.append({"nick": n, "team": t, "day": dday, "error": str(e)[:200]})
                return self.send(200, {"rows": out})
            if u.path == "/admin/fix_scope_settlements" and self.authed(q.get("token")):
                # 2026-10-08 incident: dry run by default; apply=1 corrects and logs old + new values
                # scopes=12 (Maps 1-2) is DRY RUN ONLY: a read-only replay of the new shared settlement path
                sc = tuple((q.get("scopes") or "1,123").split(","))
                return self.send(200, picklog.fix_scope_settlements(apply=q.get("apply") == "1" and "12" not in sc, scopes=sc,
                                                                    test=int(q["test"]) if (q.get("test") or "").isdigit() else None))
            if u.path == "/admin/settlement_audit" and self.authed(q.get("token")):
                # 2026-10-12 identity fix: re-derive EVERY settled pick (Maps 1-2, Map 1, Maps 1-3) through the canonical-id
                # settlement path. Dry run unless apply=1; corrections append old + new values to settlement_corrections.jsonl
                # 2026-10-12 owner review: until=<settled_at ISO> / ids=1,2,3 freeze the cohort; picks HLTV can't verify
                # are checked against BO3.gg's full scoreboard; summary.line = "N wrong among V verified; U unresolved"
                sb = CS2Data(background=True)
                try:
                    return self.send(200, picklog.fix_scope_settlements(
                        apply=q.get("apply") == "1", scopes=("12", "1", "123"),
                        test=int(q["test"]) if (q.get("test") or "").isdigit() else None, until=q.get("until") or None,
                        ids=[i for i in (q.get("ids") or "").split(",") if i.strip().isdigit()] or None,
                        bo3=sb, map_rows=cs2_scout.map_rows))
                finally:
                    sb.close()
            if u.path == "/admin/perf_check" and self.authed(q.get("token")):
                # performance model on LIVE data for given players (to prove it equals the training export)
                import perf_live
                from datetime import date as _d
                items = json.loads(q.get("items") or "[]")[:40]   # [[nick, team, opponent, lan, scope, prop, day], ...]
                out = []
                for nick, team, opp, lan, sc, prop, day in items:
                    try:
                        out.append(perf_live.projection(nick, team, opp, lan, sc, prop, _d.fromisoformat(day).toordinal()))
                    except Exception as e:
                        out.append({"error": str(e)[:200]})
                return self.send(200, {"rows": out})
            if u.path == "/admin/hltv_export" and self.authed(q.get("token")):
                # performance-model dataset (2026-10-08 rebuild): one row per player per map, totals side, with the
                # map's rounds / result, map order, LAN flag, event, both teams; date window <= 31 days per call
                import hltv
                win_, bad_ = qdates(q)
                if bad_:
                    return self.send(400, {"error": bad_})
                d0, d1 = win_
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 120000")
                        cur.execute("""SELECT mo.matchid, mo.date, mo.event, mo.lan, mm.number, mp.name, ps.playerid, ps.teamid, opp.teamid,
                                              ps.k, ps.d, ps.ek, ps.ed, ps.adr, ps.eadr, ps.kast, ps.ekast, ps.rating, ps.roundswing, h.hs,
                                              own.score, opp.score
                                       FROM match_maps mm
                                       JOIN match_overview mo USING (matchid)
                                       JOIN maps mp ON mp.mapid = mm.mapid
                                       JOIN player_stats ps ON ps.matchid = mm.matchid AND ps.mapid = mm.mapid AND ps.sideid = 0
                                       JOIN matches own ON own.matchid = mm.matchid AND own.teamid = ps.teamid AND own.mapid = mm.mapid AND own.sideid = 0
                                       JOIN matches opp ON opp.matchid = mm.matchid AND opp.teamid <> ps.teamid AND opp.mapid = mm.mapid AND opp.sideid = 0
                                       LEFT JOIN map_headshots h ON h.mapstatsid = mm.mapstatsid AND h.playerid = ps.playerid
                                       WHERE mo.date >= %s AND mo.date <= %s
                                       ORDER BY mo.date, mo.matchid, mm.number""", (d0, d1))
                        cols = ["match", "date", "event", "lan", "map_no", "map", "player", "team", "opp", "k", "d", "ek", "ed",
                                "adr", "eadr", "kast", "ekast", "rating", "swing", "hs", "own", "opp_score"]
                        rows = [[str(v) if k == "date" else v for k, v in zip(cols, r)] for r in cur.fetchall()]
                        cur.execute("SELECT playerid, name FROM players")
                        names = dict(cur.fetchall())
                        cur.execute("SELECT teamid, name, country FROM teams")
                        teams = {t: [n, c] for t, n, c in cur.fetchall()}
                        return self.send(200, {"cols": cols, "rows": rows, "players": names, "teams": teams})
                finally:
                    con.close()
            if u.path == "/admin/hltv_sides" and self.authed(q.get("token")):
                # COLLECTION ONLY (2026-10-09): per-side player rows (sideid 1/2 as stored by the scraper) and every
                # per-side score row, for the CT/T factor test; date window <= 31 days per call; never used in grading
                import hltv
                win_, bad_ = qdates(q)
                if bad_:
                    return self.send(400, {"error": bad_})
                d0, d1 = win_
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 120000")
                        cur.execute("""SELECT mo.matchid, mo.date, mm.number, ps.playerid, ps.teamid, ps.sideid, ps.k, ps.d, ps.adr, ps.kast, ps.rating
                                       FROM match_maps mm JOIN match_overview mo USING (matchid)
                                       JOIN player_stats ps ON ps.matchid = mm.matchid AND ps.mapid = mm.mapid AND ps.sideid IN (1, 2)
                                       WHERE mo.date >= %s AND mo.date <= %s ORDER BY mo.date, mo.matchid, mm.number""", (d0, d1))
                        prow = [[str(v) if i == 1 else v for i, v in enumerate(r)] for r in cur.fetchall()]
                        cur.execute("""SELECT m.matchid, mm.number, m.teamid, m.sideid, m.score
                                       FROM matches m JOIN match_maps mm ON mm.matchid = m.matchid AND mm.mapid = m.mapid
                                       JOIN match_overview mo ON mo.matchid = m.matchid
                                       WHERE mo.date >= %s AND mo.date <= %s""", (d0, d1))
                        srow = cur.fetchall()
                    return self.send(200, {"player_cols": ["match", "date", "map_no", "player", "team", "sideid", "k", "d", "adr", "kast", "rating"],
                                           "player_rows": prow, "score_cols": ["match", "map_no", "team", "sideid", "score"], "score_rows": srow})
                finally:
                    con.close()
            if u.path == "/admin/role_week.json" and self.authed(q.get("token")):
                # rr-1205 review (read-only): what HLTV's last-7-days weapon pages say vs the 90-day stats / Liquipedia,
                # whatever SCOUT_ROLE_WEEK is set to - so the week rule's real flips can be read before it is switched on
                import roles as _roles
                from datetime import date as _date, timedelta as _td
                _roles.refresh_hltv()
                cut = _date.today() - _td(days=_roles.RECENT_MAX_AGE)
                cnt = {"players": 0, "with_week": 0, "thin": 0, "stale": 0, "between": 0, "agree": 0, "no_old_role": 0, "flip": 0}
                flips, ends = [], []
                for nick, rows in list(_roles._HLTV["rows"].items()):
                    for r in rows:
                        cnt["players"] += 1
                        if r.get("week_share") is None:
                            continue
                        cnt["with_week"] += 1
                        if r.get("week_end"):
                            ends.append(str(r["week_end"]))
                        if (r.get("week_kills") or 0) < _roles.RECENT_MIN_KILLS:
                            cnt["thin"] += 1; continue
                        if not r.get("week_end") or _date.fromisoformat(str(r["week_end"])) < cut:
                            cnt["stale"] += 1; continue
                        sh = r["week_share"]
                        if _roles.RIFLE_SHARE < sh < _roles.AWP_SHARE:
                            cnt["between"] += 1; continue
                        old, src = _roles._sources_role(nick, r.get("team"))
                        if old is None:
                            cnt["no_old_role"] += 1; continue
                        if old == (sh >= _roles.AWP_SHARE):
                            cnt["agree"] += 1; continue
                        cnt["flip"] += 1
                        flips.append({"nick": nick, "team": r.get("team"), "week": "AWPer" if sh >= _roles.AWP_SHARE else "Rifler",
                                      "week_share": round(sh, 3), "week_kills": r.get("week_kills"), "week_end": str(r.get("week_end")),
                                      "now": "AWPer" if old else "Rifler", "now_source": src,
                                      "share_90d": r.get("awp_share"), "kills_90d": r.get("kills")})
                return self.send(200, {"switch_on": os.environ.get("SCOUT_ROLE_WEEK", "0").strip() == "1", "counts": cnt,
                                       "newest_week_end": max(ends) if ends else None,
                                       "flips": sorted(flips, key=lambda f: (f["team"] or "", f["nick"]))})
            if u.path == "/admin/role_snapshots" and self.authed(q.get("token")):
                import roles as _roles
                try:
                    with open(_roles.SNAP, encoding="utf-8") as f:
                        lines = f.readlines()
                except OSError:
                    lines = []
                days = [json.loads(x)["day"] for x in lines if x.strip()]
                if q.get("day"):
                    return self.send(200, next((json.loads(x) for x in lines if x.strip() and json.loads(x)["day"] == q["day"]), {}))
                return self.send(200, {"days": days})
            if u.path == "/admin/hltv_ranks" and self.authed(q.get("token")):
                import hltv
                con = hltv._connect()
                try:
                    with con.cursor() as cur:
                        cur.execute("SET statement_timeout = 60000")
                        cur.execute("SELECT date, teamid, rank, points FROM team_rankings ORDER BY date")
                        return self.send(200, {"rows": [[str(d), t, r, p] for d, t, r, p in cur.fetchall()]})
                finally:
                    con.close()
            if u.path == "/admin/hltv_history" and self.authed(q.get("token")):
                import hltv
                items = json.loads(q.get("items") or "[]")[:60]      # [[nick, cutoff, team], ...]
                return self.send(200, {"rows": [dict(hltv.history(n, c, t), nick=n, cutoff=c) for n, c, t in items]})
            if u.path == "/admin/reopen" and self.authed(q.get("token")):
                ids = [int(x) for x in (q.get("ids") or "").split(",") if x.strip().isdigit()]
                picklog.reopen(ids)
                return self.send(200, {"reopened": len(ids)})
            if u.path == "/admin/settle_now" and self.authed(q.get("token")):
                n = settle_pass()
                return self.send(200, {"settled": n or 0, **({"busy": "a settlement pass is already running"} if n is None else {})})
            if u.path == "/admin/timings" and self.authed(q.get("token")):
                return self.send(200, {"member_grades_now": MEMBER_GRADES[0], "board_size": len(BOARD),
                                       "cs2_cycle": __import__("cs2_board_cycle").cycle.status(),
                                       "threads": [t.name for t in threading.enumerate()],
                                       "requests": list(REQ_TIMES)[-qint(q, "n", 60, 1):],
                                       "search_wait": list(SEARCH_TIMES)[-qint(q, "s", 1, 1):] if q.get("s") else [],
                                       "errors_5xx": STATS["errors_5xx"], "recent_5xx": list(RECENT_5XX),     # health-12
                                       "generate": __import__("workspace_api").gen_timings(qint(q, "n", 60, 1)),
                                       "recent": list(cs2_scout.TIMINGS)[-qint(q, "n", 60, 1):]})
            if u.path == "/admin/probe" and self.authed(q.get("token")):
                # private: raw shape of the backup data sources (keys never included)
                import oddspapi
                return self.send(200, {"oddspapi": oddspapi.probe()})
            if u.path == "/admin/oddspapi_markets" and self.authed(q.get("token")):
                import oddspapi                           # read-only source inventory (2026-10-09)
                return self.send(200, oddspapi.markets_inventory(qint(q, "n", 3, 1, 20)))
            if page_navigation(u.path, self.headers):    # journey 2026-11-30: a browser opening a page that is not there gets a page,
                return self.send(404, NOT_FOUND_PAGE, "text/html; charset=utf-8")    # not raw JSON; every other request: JSON as before
            return self.send(404, {"error": "not found"})
        except CLIENT_GONE:
            self.close_connection = True                # the client left: not a server failure, nothing more to send
        except Exception as e:
            if self._sent:                              # part of a response is already out: a second one would corrupt it
                failure_body(e, u.path)                 # (logged once, under a reference)
                self.close_connection = True
                return
            return self.send(*failure_body(e, u.path))

    def search(self, q):
        if len(q) < 2 or len(q) > 64:                    # audit-1215 #63: no nick / name is longer (bounds the prefix scan)
            return self.send(200, {"results": []})
        ql = q.lower()
        # typing: a longer query can be answered from a shorter one's complete list (<8 hits)
        # HLTV first (in memory); BO3.gg only if it's down. 2026-10-09: one scan per distinct query per index load -
        # identical queries arriving together share it (a 700-member burst used to scan the whole index ~2,100 times)
        try:
            k_ = ("hlsearch", hltv._INDEX.get("at"), hltv._norm(q))

            def _hl():
                r_ = hltv.search_players(q, 8)
                return (200, json.dumps({"results": r_}).encode()) if r_ is not None else (503, b"")
            st_, body_ = shared(k_, _hl, ttl=3600)
            if st_ == 200:
                return self.send(200, body_)
        except Exception:
            pass
        hit = _SEARCH.get(ql)
        if hit and time.time() - hit[0] < 3600:
            return self.send(200, hit[1])
        for k in range(len(ql) - 1, 1, -1):              # typing: a shorter query's complete list
            prev = _SEARCH.get(ql[:k])
            if prev and time.time() - prev[0] < 3600 and prev[2] < 8:
                keep = [h for h in prev[3] if ql in (h["nick"] or "").lower() or ql in (h["name"] or "").lower()]
                body = json.dumps({"results": keep}).encode()
                if len(_SEARCH) > 20000:               # bug sweep 2026-11-06 #27: same bound as the BO3.gg path
                    _SEARCH.clear()
                _SEARCH[ql] = (time.time(), body, len(keep), keep)
                return self.send(200, body)

        def compute():
            b = CS2Data()
            try:
                hits = b.search_players(q, 8).get("results") or []
            finally:
                b.close()
            return 200, json.dumps({"results": [
                {"slug": h["slug"], "nick": h.get("nickname"),
                 "name": " ".join(x for x in (h.get("first_name"), h.get("last_name")) if x),
                 "country": (h.get("country") or {}).get("code"), "image": h.get("image_url")}
                for h in hits]}).encode()
        # audit 2026-10-26: only the BO3.gg fallback costs an upstream call per new query - one member typing or looping
        # distinct queries while the HLTV index is down must not spend the shared BO3.gg allowance. Cached queries are free.
        with _RG:
            cached_ = _RESULTS.get(("search", ql))
        if (not (cached_ and time.time() - cached_[0] < 3600) and not self.load_test()
                and not studio_rate_ok(self.rate_key(), bucket=_SEARCH_BO3_HITS, limit=SEARCH_BO3_PER_MIN)):
            return self.send(429, {"error": f"Too many searches - limit is {SEARCH_BO3_PER_MIN} a minute while search is on "
                                            "its backup source. Wait a moment.", "results": []})
        status, body = shared(("search", ql), compute, ttl=3600)
        if status == 200:
            rows = json.loads(body)["results"]
            if len(_SEARCH) > 20000:
                _SEARCH.clear()
            _SEARCH[ql] = (time.time(), body, len(rows), rows)
        return self.send(status, body)

    def client_ip(self):
        # the hop our proxy appended (Render appends the connecting address last): the first hop is whatever the client
        # sent, so a made-up X-Forwarded-For got a fresh rate-limit bucket per request (2026-10-13 audit)
        fwd = self.headers.get("X-Forwarded-For") or ""
        return fwd.split(",")[-1].strip() or self.client_address[0]

    def rate_key(self):
        """Who a rate limit counts: the signed-in Whop member (an id no header can change), else the client address."""
        sess = self.member()
        return f"whop:{sess['user']}" if sess and sess.get("user") else "ip:" + self.client_ip()

    # ------------------------------------------------------------ research tools (moneylines + slip studio)
    def moneylines(self):
        """GET /api/moneylines: one shared response for everyone, rebuilt at most every ML_TTL seconds (single flight)."""
        def compute():
            return 200, json.dumps(moneylines_payload(), default=str).encode()
        try:
            st_, body_ = shared(("moneylines",), compute, ttl=ML_TTL)
        except Exception as e:
            sys.stderr.write(f"  moneylines: {type(e).__name__}: {str(e)[:200]}\n")
            return self.send(503, {"error": "moneylines_unavailable", "label": "Market probability unavailable"})
        # the shared body is up to ML_TTL old: X-Served-At = the server's clock as THIS copy leaves, so the page measures a
        # Thunderpick quote's age from serve time, not from the cached build time (2026-10-13 review: a 179 s quote built
        # 29 s before the fetch still read as usable at a true 208 s). Per response, the body bytes stay shared.
        return self.send_shared(("moneylines",), st_, body_, headers={"X-Served-At": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})

    def studio_member(self):
        """Whose slip batches these are: the signed-in Whop member (user id), a load test (fixed id, optional X-Test-Member
        suffix so a load test can act as many members), or - only where Whop sign-in is off and access is open (local) -
        the client address. None = nobody."""
        if smoke_ns.active():                        # the smoke-test namespace (its batches live in the test slip_studio.db)
            return "smoke-test:" + smoke_ns.member()
        if self.load_test():
            sfx = re.sub(r"[^A-Za-z0-9_-]", "", str(self.headers.get("X-Test-Member") or ""))[:32]
            return "load-test" + (":" + sfx if sfx else "")
        if whop_auth.enabled():
            sess = self.member()
            return f"whop:{sess['user']}" if sess and sess.get("ok") and sess.get("user") else None
        return ("anon:" + self.client_ip()) if self.allowed() else None

    def studio_batch(self, q):
        """GET /api/slip_studio/batch[?id=]: the member's batch (default: the open one) with all its slips and exposure."""
        if not SLIP_STUDIO:
            return self.send(404, {"error": "slip_studio_off"})
        sid = self.studio_member()
        if not sid:
            return self.send(401, {"error": "members_only"})
        import slip_builder
        bid = q.get("id") or ""
        if bid and not _BATCH_RE.match(bid):
            return self.send(400, {"error": "bad batch id"})
        cur = slip_builder.current_batch(sid)
        if bid and bid != cur and not slip_builder.owns(sid, bid):
            return self.send(404, {"error": "unknown batch"})
        b = slip_builder.get_batch(bid or cur)
        if b is None:
            return self.send(404, {"error": "unknown batch"})
        return self.send(200, dict(letter_containment.cs2_slip_records(studio_tail_annotate(b)), current=(b["batch_id"] == cur), settled_batches=settled_batches(),
                                   track_record=studio_track_record(), builder_version=slip_builder.VERSION))

    def studio_history(self):
        """GET /api/slip_studio/history: the member's open batch and recent earlier ones, each slip with its legs'
        results from the pick log (hit / miss / push / void / waiting - the shadow builder's settlement rule) and the
        slip's outcome: won (every leg hit), lost (any leg missed), reduced (no leg lost, a push or void - the platform's
        rules decide the entry), live or waiting. Records are shown as stored; no payout is assumed."""
        if not SLIP_STUDIO:
            return self.send(404, {"error": "slip_studio_off"})
        sid = self.studio_member()
        if not sid:
            return self.send(401, {"error": "members_only"})
        import slip_builder
        return self.send(200, letter_containment.cs2_slip_records(studio_history_payload(slip_builder.member_batches(sid))))

    def studio_capacity(self, q):
        """GET /api/slip_studio/capacity?book=&side=&stat=&scope=[&market=]: eligible lines / matches and the most slips of each
        size they support with no repeats. Members only (like the batch); built from the shared graded-board snapshot and
        shared for STUDIO_CAP_TTL s per settings - no upstream call and no board rebuild per request."""
        if not SLIP_STUDIO:
            return self.send(404, {"error": "slip_studio_off"})
        if not self.studio_member():
            return self.send(401, {"error": "members_only"})
        raw = {k: q[k] for k in ("book", "side", "stat", "scope", "market") if q.get(k)}
        try:
            st = studio_settings(raw)
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        import slip_builder
        key = ("studio_cap",) + tuple(st[k] for k in ("book", "side", "stat", "scope", "market"))

        def compute():
            gb = studio_board(st["book"])                                    # lc-1: a held leg has no rating
            out = slip_builder.capacity(gb.get("rows") or [], st, model=gb.get("version"))
            out["board"] = {"book": st["book"], "updated": gb.get("updated"), "graded_rows": len(gb.get("rows") or [])}
            return 200, json.dumps(out, default=str).encode()
        st_, body_ = shared(key, compute, ttl=STUDIO_CAP_TTL)
        return self.send(st_, body_)

    def studio_post(self, path, n):
        """POST /api/slip_studio/build | verify | event (JSON bodies, members only, every field bounded)."""
        if n > STUDIO_BODY_MAX:
            self.close_connection = True              # the unread body would corrupt a kept-alive connection
            return self.send(413, {"error": f"body over {STUDIO_BODY_MAX} bytes"})
        body = self.rfile.read(n) if n > 0 else b""
        if not SLIP_STUDIO or path not in ("/api/slip_studio/build", "/api/slip_studio/verify", "/api/slip_studio/event"):
            return self.send(404, {"error": "not found"})
        if not self.allowed():
            return self.send(401, {"error": "members_only", "signed_in": bool(self.member()), "upgrade": whop_auth.upgrade_url(), "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED),
                                   "plans": plans.public_list()})
        sid = self.studio_member()
        if not sid:
            return self.send(401, {"error": "members_only"})
        try:
            d = json.loads(body or b"{}", parse_constant=_no_json_constant)      # NaN / Infinity: 400, never 500
            if not isinstance(d, dict):
                raise ValueError
        except ValueError:
            return self.send(400, {"error": "body must be a JSON object"})
        idem = d.get("idem")
        if idem is not None and (not isinstance(idem, str) or not _IDEM_RE.match(idem)):
            return self.send(400, {"error": "idem must be 8-64 characters of A-Z a-z 0-9 _ . : -"})
        import slip_builder
        try:
            if path == "/api/slip_studio/build":
                return self.studio_build(slip_builder, sid, d, idem)
            if path == "/api/slip_studio/verify":
                return self.studio_verify(slip_builder, sid, d, idem)
            return self.studio_event(slip_builder, sid, d, idem)
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {"error": f"slip studio failed ({type(e).__name__}) - try again"})

    def studio_build(self, sb, sid, d, idem):
        extra = set(d) - {"settings", "batch_id", "new_batch", "idem", "replace"}
        if extra:
            return self.send(400, {"error": "unknown field(s): " + ", ".join(sorted(extra))})
        if not idem:
            return self.send(400, {"error": "idem (the request id) is required"})
        try:
            st = studio_settings(d.get("settings") if d.get("settings") is not None else {})
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        nb, bid, rep = d.get("new_batch", False), d.get("batch_id"), d.get("replace")
        if not isinstance(nb, bool):
            return self.send(400, {"error": "new_batch must be true or false"})
        if bid is not None and (not isinstance(bid, str) or not _BATCH_RE.match(bid)):
            return self.send(400, {"error": "bad batch id"})
        if rep is not None and (not isinstance(rep, str) or not _SLIP_RE.match(rep) or nb):
            return self.send(400, {"error": "replace must be a stored slip id of this batch (not with new_batch)"})
        if not self.load_test() and not studio_rate_ok(sid, idem):
            return self.send(429, {"error": f"Too many builds - limit is {STUDIO_BUILDS_PER_MIN} a minute. Wait a moment."})
        if rep:
            old = sb.get_slip(rep)
            if not old or not old.get("batch_id") or not sb.owns(sid, old["batch_id"]) or (bid and bid != old["batch_id"]):
                return self.send(404, {"error": "unknown slip"})
            batch = old["batch_id"]
            st = dict(st, book=(old.get("settings") or {}).get("book") or old.get("book") or st["book"])
        elif nb:
            batch = sb.new_batch(sid, key="nb:" + idem)
        elif bid:
            if not sb.owns(sid, bid):
                return self.send(404, {"error": "unknown batch"})
            batch = bid
        else:
            batch = sb.current_batch(sid)
        gb = studio_board(st["book"])                                        # lc-1: a held leg has no rating
        try:
            res = sb.build(gb["rows"], st, batch=batch, key=idem, model=gb.get("version"), replace=rep)
        except ValueError as e:
            if "closed" in str(e):
                return self.send(409, {"error": str(e), "current_batch": sb.current_batch(sid)})
            return self.send(400, {"error": str(e)})
        return self.send(200, dict(res, settled_batches=settled_batches(), track_record=studio_track_record(),
                                   board={"book": st["book"], "updated": gb.get("updated"), "graded_rows": len(gb.get("rows") or []),
                                          "feed_state": (gb.get("feed") or {}).get("state"), "error": gb.get("error")}))

    def _studio_slip(self, sb, sid, d):
        sl = d.get("slip")
        slip_id = sl.get("slip_id") if isinstance(sl, dict) else sl if sl is not None else d.get("slip_id")
        if not isinstance(slip_id, str) or not _SLIP_RE.match(slip_id):
            return None, self.send(400, {"error": "slip must be a stored slip id (preview slips can't be verified)"})
        rec = sb.get_slip(slip_id)
        if not rec or not rec.get("batch_id") or not sb.owns(sid, rec["batch_id"]):
            return None, self.send(404, {"error": "unknown slip"})
        return rec, None

    def _studio_events_ok(self, sid, idem):
        """verify + event: their own per-member bucket (a loop on them can't grow slip_studio.db or eat build quota)."""
        return self.load_test() or studio_rate_ok(sid, idem, bucket=_STUDIO_EV_HITS, limit=STUDIO_EVENTS_PER_MIN)

    def studio_verify(self, sb, sid, d, idem):
        """Before copying: the platform's board is refreshed (graded snapshot <= 2 s old, the shared feed), then every leg is
        checked. Any change -> action 'rebuild' with what changed; the old chance is never carried to a new line."""
        if set(d) - {"slip", "slip_id", "idem"}:
            return self.send(400, {"error": "unknown field(s)"})
        if not self._studio_events_ok(sid, idem):
            return self.send(429, {"error": f"Too many checks - limit is {STUDIO_EVENTS_PER_MIN} a minute. Wait a moment."})
        rec, err = self._studio_slip(sb, sid, d)
        if rec is None:
            return err
        book = rec.get("book") or "underdog"
        dead = sb.slip_status(rec["batch_id"], rec["slip_id"])
        if dead:
            # 2026-10-21: a replaced / changed / dismissed slip no longer counts toward the batch (exposure, usage) - it
            # got ok + copy_text again when its lines happened to be unchanged. Never copied: a changed or dismissed one
            # is rebuilt (replace), a replaced one points at its replacement.
            why = {"replaced": "this slip was replaced - copy its replacement",
                   "changed": "a line on this slip changed since it was built - it is rebuilt from the current board",
                   "dismissed": "this slip was dismissed - build again for a current one"}[dead["status"]]
            return self.send(200, {"ok": False, "action": "replaced" if dead["status"] == "replaced" else "rebuild",
                                   "status": dead["status"], "replaced_by": dead.get("replaced_by"), "changes": [why],
                                   "legs": [], "slip_id": rec["slip_id"], "batch_id": rec["batch_id"], "book": book,
                                   "copy_text": None})
        feed = prizepicks.board() if book == "prizepicks" else underdog.board()
        graded = studio_board(book, max_age=2)                                 # lc-1: a held grade reads Lean
        v = sb.verify_before_copy(rec, {book: {"feed": feed, "graded": graded}}, model=graded.get("version"))
        # one stored row per request id - or per slip per 30 s without one (the answer is still computed every time)
        key = "v:" + (idem or f"{rec['slip_id']}:{int(time.time() // 30)}")
        if not v["ok"] and v.get("transient"):
            # audit-1215 #5: only "can't be confirmed right now" (a feed / HLTV outage) - no 'verify_changed' event (that
            # marks the slip changed for good); not copied now, verified again once the sources recover
            v = dict(v, action="retry")
        try:
            if v["action"] != "retry":
                sb.record_event(rec["batch_id"], rec["slip_id"], "verify_ok" if v["ok"] else "verify_changed",
                                key=key, detail={"changes": v["changes"][:10]})
        except ValueError:
            pass
        out = dict(v, slip_id=rec["slip_id"], batch_id=rec["batch_id"], book=book,
                   copy_text=sb.copy_text(rec) if v["ok"] else None)
        if v["ok"]:
            out["line_advantages"] = slip_line_advantages(rec.get("legs") or [])
        if PP_OPEN_LINK and v["ok"] and not android_member.native(self.headers):
            out.update(studio_open_link(rec, feed))
        return self.send(200, out)

    def studio_event(self, sb, sid, d, idem):
        if set(d) - {"batch_id", "slip_id", "kind", "idem"}:
            return self.send(400, {"error": "unknown field(s)"})
        kind, bid = d.get("kind"), d.get("batch_id")
        if kind not in sb.EVENT_KINDS:
            return self.send(400, {"error": "kind must be one of " + ", ".join(sb.EVENT_KINDS)})
        if not isinstance(bid, str) or not _BATCH_RE.match(bid):
            return self.send(400, {"error": "bad batch id"})
        if not isinstance(d.get("slip_id"), str) or not _SLIP_RE.match(d["slip_id"]):
            return self.send(400, {"error": "bad slip id"})
        if not self._studio_events_ok(sid, idem):
            return self.send(429, {"error": f"Too many requests - limit is {STUDIO_EVENTS_PER_MIN} a minute. Wait a moment."})
        if not sb.owns(sid, bid):
            return self.send(404, {"error": "unknown batch"})
        key = idem or f"e:{d['slip_id']}:{kind}:{int(time.time() // 30)}"       # no request id: one row per 30 s
        try:
            new = sb.record_event(bid, d["slip_id"], kind, key=key)
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        return self.send(200, {"ok": True, "duplicate": not new})


    def grade(self, q):
        load_test = self.load_test()                     # owner's own tests
        if not load_test and not rate_ok(self.rate_key()):
            return self.send(429, {"error": f"Too many grades - limit is {RATE_LIMIT} a minute. "
                                            f"Wait a moment and try again."})
        name = q.get("player", "").strip()
        try:
            line = float(q.get("line", ""))
        except ValueError:
            return self.send(400, {"error": "Enter the line as a number, e.g. 27.5"})
        if not name:
            return self.send(400, {"error": "Enter a player name"})
        prop = q.get("prop", "kills") if q.get("prop") in ("kills", "hs") else "kills"
        lt = q.get("line_type", "standard") if q.get("line_type") in ("standard", "goblin", "demon") else "standard"
        scope = q.get("maps") if q.get("maps") in ("12", "123", "1") else "12"
        # 2026-10-09 audit: 79 member lines were impossible (e.g. a 1675 headshot line); the old pipeline then pulled its
        # projection toward the line (846 HS). Generous plausible ranges - anything outside is a typo, not a prop.
        hi_ = PLAUSIBLE_MAX[prop][scope]
        if not (0 < line <= hi_):
            return self.send(400, {"error": f"{line} doesn't look like a real {'headshots' if prop == 'hs' else 'kills'} line for "
                                            f"{ {'1': 'Map 1', '12': 'Maps 1-2', '123': 'Maps 1-3'}[scope]} (expected between 0 and {hi_}). Check the number."})
        slug, match = q.get("slug") or None, q.get("match") or None
        opp = (q.get("opponent") or "")[:60].strip() or None
        team = (q.get("team") or "")[:60].strip() or None     # board click: the team the board graded him for (namesakes)
        mstart = (q.get("start") or "")[:32].strip() or None   # board click: the line's start (a misspelled book opponent)
        if mstart and not re.fullmatch(r"[0-9T:.+\-Z ]{10,32}", mstart):
            mstart = None
        pkey = (slug or name).lower()
        # the card's platform (board / match-players clicks send it): its stake cap is its own board's; no platform (typed
        # card, Slate, a share link without one) = the board that lists this exact pick (board_stake, Underdog first)
        book = ("prizepicks" if q.get("book") == "prizepicks" or lt in ("goblin", "demon") else
                "underdog" if q.get("book") == "underdog" else None)
        less_av = feed_less_available(name, prop, scope, line, lt, book, mstart)   # the feed's sides, as the board grades
        # Codex decision 4 (2026-12-03): the feed's More side for this exact line too. The grade never reads it (grader.py is frozen;
        # only the Under is a grading input) - a card whose Grader side is a More the feed states is not offered is shown as such
        more_av = feed_less_available(name, prop, scope, line, lt, book, mstart, side="over")
        key = (pkey, line, prop, lt, match, (opp or "").lower(), scope, (team or "").lower(), book, (mstart or "")[:16] if opp else "",
               less_av, units_all.key()) + (("more_av", False) if more_av is False else ())
        if smoke_ns.active():                            # smoke test: its own card build (never logged), never the members' cached card
            key = ("test_ns", "card") + key

        t_in = time.time()

        def compute():
            tm = {"queued": round(time.time() - t_in, 2)}
            t0 = time.time()
            with player_lock(pkey):                     # one assembly per player at a time
                tm["player_lock"] = round(time.time() - t0, 2)
                warm = time.time() - _WARM.get(pkey, 0) < WARM_FOR
                t0 = time.time()
                with (FAST_SLOTS if warm else COLD_SLOTS):
                    tm["slot"], tm["warm"] = round(time.time() - t0, 2), warm
                    t0 = time.time()
                    res = cs2_scout.grade(name, line, prop, lt, slug=slug, faceit_key=faceit_key(), scope=scope,
                                          match=match, opponent=opp, team_hint=team, match_start=mstart, less_available=less_av)
                    tm["grade"] = round(time.time() - t0, 2)
            t0 = time.time()
            if res.get("error"):
                body_ = {"error": res["error"][0].upper() + res["error"][1:]}
                if "check the spelling" in res["error"]:    # "Did you mean ...?" - real nicks from the HLTV index (in memory)
                    try:
                        import hltv
                        body_["suggestions"] = hltv.suggest_nicks(name, 5)
                    except Exception:
                        body_["suggestions"] = []
                return 404, json.dumps(body_).encode()
            pb_ = res.get("player_block") or {}
            mark_warm(pkey, name, (pb_.get("player") or {}).get("slug"), (pb_.get("player") or {}).get("nick"))
            if scope == "123":                           # display only: his Maps 1-3 record (never a grade input)
                try:
                    pb_["recent_form_123"] = records.maps123_record(pb_, line, "headshots" if prop == "hs" else "kills")
                except Exception:
                    traceback.print_exc()
            res["verdict"] = verdict(res.get("grade"))
            res["caps"] = stake_caps()
            outage = grade_transient(res.get("grade") or {})        # HLTV or Thunderpick blip (owner 2026-10-13)
            held = benched_hold(pb_)                                # av-cs2-1: benched on his own team (never logged)
            try:
                res["underdog"] = underdog.line_for((pb_.get("player") or {}).get("nick") or name, prop)
                if PP_OPEN_LINK and res["underdog"] and ud_row_link(res["underdog"].get("id")):   # a copy: never the board's row
                    res["underdog"] = dict(res["underdog"], ud_app_link=ud_row_link(res["underdog"].get("id")))
            except Exception:
                res["underdog"] = None
            try:                                         # comparison panel: context only, never changes the grade
                tc = time.time()
                ub = underdog.board()
                res["comparison"] = comparison.panel(res, ub["rows"] + prizepicks.board()["rows"], board_at=ub.get("at"), id_map=ud_id_map(ub["rows"]))
                tm["comparison"] = round(time.time() - tc, 3)
            except Exception:
                res["comparison"] = {"error": "comparison unavailable"}
            tm["underdog"] = round(time.time() - t0, 2)
            t0 = time.time()
            if not outage and not held and not smoke_ns.active():   # an outage grade is never logged as a live forecast (2026-10-13 audit:
                try:                                     # the board path skipped it, member card lookups did not); a smoke test never is
                    picklog.log_async(res, res["verdict"], test=load_test)   # written in the background
                except Exception:
                    traceback.print_exc()
            tm["log"] = round(time.time() - t0, 2)
            if not outage and grade_display.bo3_shadow(res.get("grade")):
                withhold_shadow(res)                     # sr-bo3-2: logged above, hidden here (no chance / letter / side / stake)
            try:                                         # the card's distribution chart (display only, dist_view.py)
                import dist_view
                res["dist_view"] = None if outage else dist_view.view(res.get("grade"))
            except Exception:
                res["dist_view"] = None
            try:                                         # ec-1: after the pick log - the card prints the calibrated chance,
                res = esports_cal.cs2_card(res)          # letter and stake (new dicts; the logged row keeps the model's own)
            except Exception:
                traceback.print_exc()
            try:                                         # after logging: the log keeps the grader's own stake
                res["verdict"] = board_stake(res, prop, scope, line, lt, book or ("underdog", "prizepicks"))
                vv = res["verdict"]
                if isinstance(vv, dict) and vv.get("side"):          # the board row's cap words, on the card too (new dict:
                    g_ = res.get("grade") or {}                      # the logged verdict is being written in the background)
                    own = dict(vv, units=vv.get("units_full") or vv.get("units"))
                    # dstat: the board's own data badge, sent with the card (2026-10-13 audit: thin HLTV history read
                    # "Limited history" on the board and "Data complete" on the card for the same line)
                    ds_ = comparison.data_status(g_, vv)
                    res["verdict"] = dict(vv, cap_reason=cap_reason_text(stake_cap_reasons(g_, own, source=odds_selected(res.get("odds"))) if (vv.get("units") or 0) > 0 else [],
                                                                         vv.get("cap_n")),
                                          dstat=ds_, flagged=bool(ds_[0] in ("verify", "limited") or has_warning(g_)))
                    if card_side_unavailable(vv.get("side"), less_av, more_av):   # the feed offers no such side for this exact line:
                        # shown as such, never a pick: no stake on the card (the logged verdict / grade are written as they are)
                        res["verdict"].update(side_unavailable=SIDE_NOT_OFFERED, units=0.0,
                                              **({"units_model": 0.0} if "units_model" in res["verdict"] else {}))
                vv = res["verdict"]
                if isinstance(vv, dict) and vv.get("side"):          # display gd-1: grade / stake reason / availability
                    keep_sr = vv.get("stake_reason")
                    res["verdict"] = vv = dict(vv, **grade_display.annotate(res.get("grade") or {}, vv,
                                                                            dict(vv, unavailable=vv.get("side_unavailable"))))
                    if keep_sr:
                        vv["stake_reason"] = keep_sr
                if isinstance(vv, dict):                 # identity of this grade (night/consistency 2026-10-23): the model
                    vv = res["verdict"] = card_identity(res, vv, prop, scope, line, book)   # version + match id, as a board row
                for x in res.get("ladder") or []:        # the ladder's own line = the card's verdict (same-match cap included)
                    if isinstance(vv, dict) and vv.get("side") and float(x.get("line") or -1) == float(line):
                        x.update(side=vv["side"], p=vv.get("p"), grade=vv.get("grade"), units=vv.get("units") or 0.0,
                                 state=vv.get("state"), model_grade=vv.get("model_grade"), stake_reason=vv.get("stake_reason"),
                                 available=vv.get("available"))
                    else:
                        x.update(grade_display.annotate_item(x))
            except Exception:
                traceback.print_exc()
            if outage:                                   # no grade of its own: the board's saved grade of this exact pick
                cs_ = _transient_causes(res.get("grade") or {})     # (stale) or data unavailable; temporary numbers withheld
                try:
                    res["verdict"] = card_identity(res, outage_verdict(res, prop, scope, line, res["verdict"], book or ("underdog", "prizepicks"), lt),
                                                   prop, scope, line, book)
                    res["hltv_outage"] = outage_info(res, cs_)
                except Exception:                        # fail closed: never the temporary grade or its stake
                    traceback.print_exc()
                    res["verdict"] = {"side": None, "p": None, "grade": None, "units": 0.0, "state": "UNAVAILABLE",
                                      "unavailable": True, "kept_from_board": False, "stale": False, "temporary": False,
                                      "reason": "Live data unavailable - no grade for this line until it is back"}
                    res["hltv_outage"] = {"rows": [], "causes": cs_, "odds_note": None, "unavailable": True}
                withhold_temporary(res)
            if held:                                     # after every other verdict step: no side, letter or stake
                withhold_availability(res)
                try:
                    res["verdict"] = card_identity(res, res["verdict"], prop, scope, line, book)
                except Exception:
                    traceback.print_exc()
            res["veto"] = card_veto(res)                 # map veto panel: the background's stored answer (display only)
            res["role_label"] = card_role_label(res)     # role tag (display only, after the pick log; role_display.py)
            res["map_chances"] = card_map_chances(res)   # HLTV map chances (display only, weight 0; after the pick log)
            res = letter_containment.cs2_card(res)       # lc-1: after the pick log - a held market reads Lean, 0U (display only)
            res = units_all.cs2_card(res)                # ua-1: last - the card's stake as the board shows it (display only)
            try:                                         # std-1: a letter only at the prop's standard line (display only)
                res = letter_containment.std_card(res, _bs_rows(), line, lt, book)
            except Exception:
                traceback.print_exc()
            t0 = time.time()
            body = card_body(res)
            tm["json"] = round(time.time() - t0, 2)
            REQ_TIMES.append(dict(tm, player=name, at=round(time.time()), total=round(time.time() - t_in, 2)))
            return 200, body, (5 if outage else None)    # an outage grade is reused for 5 s, not 60

        status, body = shared(key, compute)
        # a card is one shared body per key (700 members on one card share it): gzip + ETag made once, 304 on revisit
        # (audit 2026-10-26: cards of ~60 KB went uncompressed with no-store). Body bytes unchanged; non-200 via send().
        # The compressed copy is kept 5 s (an outage card is reused for 5 s only - nothing of it may outlive that).
        return self.send_shared(("card",) + key, status, body, keep=5)

    # ------------------------------------------------------------ Phase 10 admin (private)
    def load_test(self):
        """The owner's load-test / audit header - constant-time compare like the admin token."""
        import hmac
        return bool(ADMIN_TOKEN) and token_eq(self.headers.get("X-Load-Test"), ADMIN_TOKEN)

    def _sports_on(self, path, q=None):
        """Sports (sports/, NFL/NBA) is behind SPORTS_UI (/sports, /sports/<asset>) and SPORTS_API (/api/sports/*), both
        OFF by default. Read from the environment here, so with the flags off nothing from sports is ever imported.
        SPORTS_UI=owner (staged access, 2026-10-24): the page, its assets, the nav link and /api/sports/token are served
        ONLY to a paid member whose allow id is listed in SPORTS_UI_ALLOW (comma-separated, sports_allow_id); everyone
        else gets exactly the flags-off answer (the request falls through to the esports routes). The other
        /api/sports/* paths keep following SPORTS_API. /api/sports/whoami answers only the owner's admin token (to read
        the allow id of the signed-in session) - for anyone else it is an unknown route too."""
        page = path == "/sports" or path.startswith("/sports/")
        if os.environ.get("SPORTS_UI", "").strip().lower() == "owner":
            if page or path == "/api/sports/token":
                return self._sports_owner()
            if path == "/api/sports/whoami":
                return self.authed((q or {}).get("token"))
        flag = "SPORTS_UI" if page else "SPORTS_API"
        return os.environ.get(flag, "").strip().lower() in ("1", "true", "yes", "on")

    def _sports_owner(self):
        """SPORTS_UI=owner: the existing server-side paid check FIRST, then the member's allow id against the list.
        No list = nobody (fails closed). Load-test / anonymous requests have no member, so they never qualify."""
        allow = {x.strip().lower() for x in os.environ.get("SPORTS_UI_ALLOW", "").split(",") if x.strip()}
        if not allow or not self.allowed():
            return False
        who = self.member() or {}
        user = who.get("user")
        return (bool(user) and not who.get("tester") and not who.get("reviewer")
                and not str(user).startswith("demo_") and sports_allow_id(user) in allow)

    def _workspace_on(self, q):
        """The research workspace preview: SCOUT_WORKSPACE_PREVIEW on (default off) for anyone who already passes the paid
        check - sign-in off on a local run passes it, a signed-out visitor on the live site never does - or the owner: the
        admin token (?token= or X-Admin-Token) or the SPORTS_UI_ALLOW allow list. The page's scripts and styles carry no
        token, so with ?token= they are authorised from the page URL in their same-origin Referer."""
        if os.environ.get("SCOUT_WORKSPACE_PREVIEW", "").strip().lower() in ("1", "true", "yes", "on") and self.allowed():
            return True
        token = q.get("token")
        ref = urlparse(self.headers.get("Referer") or "")
        if not token and ref.path == "/preview/workspace":
            token = (parse_qs(ref.query).get("token") or [None])[0]
        return self.authed(token) or self._sports_owner()

    def _workspace_api(self, method, path, q, n=0, prefix=WORKSPACE_API):
        """The one workspace API hook. This module is passed in: `import server` from there would load a second copy."""
        import workspace_api
        return workspace_api.handle(self, sys.modules[__name__], method, path, q, n, prefix)

    def _upgrade_on(self, q):
        """The upgraded member pages. SCOUT_UPGRADE unset or on (owner 2026-11-03: "make it live"): every member who passes the paid
        check. SCOUT_UPGRADE=owner: the owner only, by the admin token (?token=, X-Admin-Token, or a same-origin Referer from a page opened with it, since the page's scripts
        and styles carry no token) or the SPORTS_UI_ALLOW allow list. SCOUT_UPGRADE=off: nobody."""
        flag = os.environ.get("SCOUT_UPGRADE", "").strip().lower()
        if flag in ("0", "false", "no", "off"):
            return False
        if flag in ("", "1", "true", "yes", "on") and self.allowed():
            return True
        token = q.get("token")
        if not token and self.headers.get("Referer"):
            ref = urlparse(self.headers.get("Referer"))
            if ref.path in ("/", "/index.html", "/lol", "/sports", "/sports/", "/sports/results"):
                token = (parse_qs(ref.query).get("token") or [None])[0]
        if self.authed(token):
            return True
        allow = {x.strip().lower() for x in os.environ.get("SPORTS_UI_ALLOW", "").split(",") if x.strip()}
        user = whop_auth.cookie_user(self.cookie(whop_auth.COOKIE)) if allow else None      # read from the signed cookie: a member off the
        return bool(user) and sports_allow_id(user) in allow and self._sports_owner()       # list never reaches Whop on a page load

    def _sports_route(self, u, q, delete=None):
        """Sports answers through sports/gateway.py (standard library only). In the default SPORTS_API_MODE=service the
        sports API runs in its own process / Render service: this thread only mints a member token after the server-side
        paid check, serves the static page, or answers 404 - it never runs sports queries. Any sports failure is a 503
        for that sports request only (sports/tests/test_isolation_server.py). delete: only from account_delete.py, never from a request."""
        try:
            from sports import gateway
            code, body, ctype, hdrs = gateway.handle_get(
                u.path, u.query, q, member=lambda: (self.member() or {}).get("user"), allowed=self.allowed,
                admin=lambda: self.authed(q.get("token")), headers=self.headers, delete=delete)
        except Exception as e:                          # noqa: BLE001 - sports must not break esports
            sys.stderr.write(f"  sports route failed: {type(e).__name__}: {str(e)[:200]}\n")
            return self.send(503, {"error": "sports_unavailable"})
        if code == 200 and u.path in ("/sports", "/sports/"):
            body = units_all.mark_html(body)            # ua-1: the classic NBA/NFL board words stakes as the hub shows them (off: as is)
        if code == 200 and u.path in ("/sports", "/sports/", "/sports/results"):
            body = build_stamp(body)                    # the build id in its head (no commit set = unchanged)
        if code == 200 and u.path in ("/sports", "/sports/", "/sports/results") and self._upgrade_on(q):
            body = member_page(None, upgrade_page(body, "sports-results" if u.path == "/sports/results" else "sports"))[1]
        if code == 200 and u.path in ("/sports", "/sports/", "/sports/results") and isinstance(body, bytes) and self._v3_on():
            body = ui_v3.page(body, "sports-results" if u.path == "/sports/results" else "sports")      # v3: styling only
        return self.send(code, body, ctype, hdrs)

    def _find_signin(self, u):
        """signin-1223: '/' on propsgrader.com while the sign-in lives on the member address (whop_auth.HOME_NOTE has the why). True = sent
        there to look. Only for the iPhone app and a browser that started a sign-in here; everybody else, other pages, crawlers and a
        sign-in that just failed get this page at once. The page's own part after # stays with the browser through both steps."""
        if getattr(self, "_head", False) or not (whop_auth.enabled() and whop_auth.find_on()) or not seo.canonical_host(self.headers.get("Host")):
            return False
        note = self.cookie(whop_auth.HOME_NOTE)
        if note == "0" or "signin_error" in u.query or whop_auth.HOME_ASKED in u.query:
            return False
        if note != "1":
            import iphone_welcome
            if not iphone_welcome.APP_UA.search(self.headers.get("User-Agent") or ""):
                return False
        home = whop_auth.member_origin(self.headers.get("Host"))
        here = "/" + ("?" + u.query if u.query else "")
        if not home or reviews.safe_next(here) != here:     # an address the sign-in could not bring back exactly is left alone
            return False
        self.redirect(home + whop_auth.HOME_PATH + ("?next=" + quote(here, safe="") if u.query else ""),
                      [whop_auth.home_note("1" if note == "1" else "2")])
        return True

    def _signin_home(self, q):
        """/auth/home. On the member address: the page asked for when this browser is signed in, else back to propsgrader.com. There: the page,
        with the note not to look again for a while. Both addresses are ours and fixed; `next` passes the sign-in's own allow-list."""
        target = reviews.safe_next(q.get("next") or "") or "/"
        host = self.headers.get("Host")
        import iphone_welcome
        app = bool(iphone_welcome.APP_UA.search(self.headers.get("User-Agent") or ""))
        if whop_auth.member_origin(host) is not None:
            if not self.cookie(whop_auth.HOME_NOTE):        # sent away with a note and back without one: this browser keeps no cookies, so the address says it, or it would be sent round for ever
                target += ("&" if "?" in target else "?") + whop_auth.HOME_ASKED
            return self.redirect(target, [whop_auth.home_note("0", app)])
        gone = self.signed_out()
        if app:                                             # admin/health: how often the app opened the other address although it was signed in
            key = "app_home_out" if gone else "app_home_found"
            STATS[key] = STATS.get(key, 0) + 1
        away = [whop_auth.set_cookie("", 0)] if whop_auth.session_ended(self.cookie(whop_auth.COOKIE)) else []
        if not gone or seo.canonical_host(host) or not os.environ.get("PUBLIC_URL"):
            return self.redirect(target, away)
        if app and target == "/" and self._apple_back():    # its "Welcome back" page stands on this address, where the note is
            return self.redirect(target, away)
        return self.redirect(seo.base() + whop_auth.HOME_PATH + ("?next=" + quote(target, safe="") if target != "/" else ""), away)

    def _apple_check(self):
        """/auth/apple/check: may Apple's payment sheet open for this Whop account? 'clear' only with Whop's own answer of right now (never the
        "no" kept for 30 s), so nobody who has just paid there pays a second time. No answer from Whop = not clear, and the page then
        leaves the sign-in alone."""
        import apple_purchase
        value = self.cookie(whop_auth.COOKIE)
        user, said = whop_auth.cookie_user(value), None
        due = False
        if apple_purchase.enabled():
            if not value:
                said = False                               # nobody signed in: no account to lose
            elif user and value.startswith("apple."):
                # A Whop checkout can outlive a switch to Apple. An Apple account
                # never clears a Whop sign-out, including during a billing retry.
                current = self.member() or {}
                if current.get("ok"):
                    said = True
                elif current.get("due"):
                    said, due = False, True
            elif user and studio_rate_ok(user, bucket=_APPLE_CHECK_HITS, limit=20):
                said = whop_auth.checkout_status(value, user)
                due = said is False and whop_auth.past_due(user)
        if said and not (self.member() or {}).get("ok"):
            said = None                                    # another answer already replaced this yes
        if user and whop_auth.cookie_user(value) != user:
            said, due, self._renew = None, False, None       # logout or deletion during the call
        return self.send(200, {"clear": said is not None, "member": said is True,
                               **({"past_due": True} if due else {})})

    def _apple_back(self):
        """Signed out of an Apple subscription in this app, and it can still be brought back here (whop_auth.APPLE_NOTE)."""
        import tour_v2
        return self.cookie(whop_auth.APPLE_NOTE) == "1" and whop_auth.apple_back_on() and tour_v2.app_on() and tour_v2.restore_on()

    def _app_first_page(self, u):
        """What the iPhone app opens with for someone without a board; True when it was sent. Only for '/' asked by the app's own web view
        (iphone_welcome.eligible: a sign-in that came back with a code counts too).
        - signed out: opening screen, sign-in, tour and plans (tour_v2.app_page). SCOUT_APP_TOUR=0, or a page that cannot be built, gives
          the earlier welcome instead, and if that fails too the landing answers as it does for Safari.
        - signed out of an Apple subscription: the same page, opened on "Welcome back" with one button to the board (_apple_back).
        - signed in with a Whop account that has no membership, or whose last payment failed: the same page, opened on the screen that says
          so. Off or broken, the member page's own gate stays as it was.
        A member, Safari and every other address get what they always got; nothing here opens or changes a session."""
        if u.params or not self._v3_on():
            return False
        import iphone_welcome as welcome
        if not welcome.eligible(u.path, u.query, self.headers.get("User-Agent")):
            return False
        signed = account = not self.signed_out()
        if signed:
            who = whop_auth.cookie_refused(self.cookie(whop_auth.COOKIE)) and self.member() or {}
            if who.get("ok") is not False:
                return False
            account = "due" if whop_auth.past_due(who.get("user")) else "none"      # a payment that failed, or no membership at all
            if who.get("billing_provider") == "apple":      # subscribed in the app: Apple says it ended, or that it could not charge
                account = "apple-due" if who.get("due") else "apple-ended"
        elif self._apple_back():
            account = "apple-back"

        def tour():
            import tour_v2
            body = tour_v2.app_page(web_file, account) if tour_v2.app_on() else None
            if body and leave:                          # four links in one line: a phone under 390 px says "Help" (web/tour/app.css .hlong)
                body = body.replace(b'>Help with signing in</a>', b'>Help<span class="hlong">&nbsp;with signing in</span></a>', 1)
                body = body.replace(b'<a href="/terms">Terms</a></nav>', b'<a href="/terms">Terms</a><a href="/?account=delete">Delete account</a></nav>', 1)
            return body

        leave = signed and whop_auth.delete_on()      # delacct-1224: signed in without a plan, so without the account card
        ways = [(("page", "app-tour", account, *(("delete",) if leave else ())), "app_tour_fallback", tour)]
        if not signed:
            ways.append((("page", "iphone-welcome"), "iphone_welcome_fallback", lambda: welcome.page(web_file)))
        for key, stat, build in ways:
            try:
                body = build()
            except Exception:                           # a missing example must never strand the login
                STATS[stat] = STATS.get(stat, 0) + 1
                continue
            if body is not None:
                self.send_shared(key, 200, body, "text/html; charset=utf-8", keep=600, headers={
                    "Cache-Control": "private, no-store",
                    "Vary": "Accept-Encoding, User-Agent, Cookie",
                    "X-Robots-Tag": "noindex, nofollow",
                    "Referrer-Policy": "no-referrer",
                })
                return True
        return False

    def _v3_on(self):
        """v3 interface (web/UI_V3.md) for this request: SCOUT_UI_V3=1 (everyone), or the owner's preview cookie (an HMAC of ADMIN_TOKEN
        that /preview/v3 sets for the owner only). Off and no cookie = two cheap reads, and every caller sends exactly what it sent before."""
        if ui_v3.ui_v3_default():
            return True
        c = self.cookie(ui_v3.COOKIE)
        return bool(c) and ui_v3.preview_ok(c, ADMIN_TOKEN)

    def _v3(self, key, body, name):
        """-> (key, 200, body) for send_shared: unchanged when v3 is off; else the v3 copy under its own cache key (the iPhone app's
        own copy of the member page under one more: app-native-1223)."""
        if not self._v3_on():
            return key, 200, body
        if ui_v3.for_app(name, self.headers.get("User-Agent")):
            key, body = key + ("v3", "app"), ui_v3.page(body, name, app=True)
        else:
            key, body = key + ("v3",), ui_v3.page(body, name)
        key, body = asset_versions.page(sys.modules[__name__], key, body)    # speed-1222
        return key, 200, body

    def _long_lived(self, u, q, file):
        """speed-1222 (SCOUT_ASSET_VERSIONS): the headers of a file asked for by the hash of its own bytes; None = as before."""
        return asset_versions.headers(u.path, web_file(file) if isinstance(file, str) else file, q.get("v")) if q.get("v") else None

    def _v3_owner(self, q):
        """Who may turn the v3 preview on: the owner by the admin token (?token= / X-Admin-Token) or on the SPORTS_UI_ALLOW list, the
        same owner test as _upgrade_on's (read from the signed cookie, then the paid check)."""
        if self.authed(q.get("token")):
            return True
        allow = {x.strip().lower() for x in os.environ.get("SPORTS_UI_ALLOW", "").split(",") if x.strip()}
        user = whop_auth.cookie_user(self.cookie(whop_auth.COOKIE)) if allow else None
        return bool(user) and sports_allow_id(user) in allow and self._sports_owner()

    def _img_route(self, u, q):
        """/img/<p|t>/<sport>/<token>.webp (stored pictures only, never an upstream call on this thread) and /img/index/<sport>.json
        (members: which board players have a READY picture; the same gates as that sport's /api/upgrade/board read, so a sport a
        member cannot see is a 404 here too). Only while v3 is on for this request; False = not sent."""
        if not self._v3_on():
            return False
        import img_cache
        m = img_cache.INDEX_ROUTE.match(u.path)
        if m:
            if not self.allowed():
                self.send(403, {"error": "members only"})
                return True
            import workspace_api
            if not self._upgrade_on(q) or workspace_api._sport_q(self, sys.modules[__name__], {"sport": m.group(1)}) is None:
                self.send(404, {"error": "not found"})
                return True
            import img_index
            body = img_index.member_index(sys.modules[__name__], m.group(1))
            if isinstance(body, img_index.Warming):
                self.send(200, body, headers={"Cache-Control": "private, no-store"})
                return True
            # the empty list (sent while the first build runs) has its own key: it never replaces the real list's ETag / gzip copy
            cc = None if body is img_index.EMPTY else {"Cache-Control": "private, max-age=15, stale-while-revalidate=60"}
            self.send_shared(("img_index", m.group(1)) + (("empty",) if body is img_index.EMPTY else ()), 200, body, headers=cc, keep=60)
            return True
        hit = img_cache.answer(u.path, self.headers.get("If-None-Match"))
        if hit is None:
            return False
        code, body, ctype, hdrs = hit
        self.send(code, body, ctype, hdrs)
        return True

    def _v3_route(self, u, q):
        """/v3/* assets and the owner's /preview/v3 switch. True = answered; False = not for this request (nothing was sent, so the
        caller goes on to its unknown-route answer)."""
        if u.path.startswith("/v3/"):
            hit = ui_v3.route(u.path) if self._v3_on() else None
            if hit is None:
                return False
            body, ctype, key = hit
            cc = ("public, max-age=604800, immutable"
                  if u.path.startswith(("/v3/font/", "/v3/art/", "/v3/photo/"))
                  else "public, max-age=120, stale-while-revalidate=86400")
            self.send_shared(key, 200, body, ctype, self._long_lived(u, q, body) or {"Cache-Control": cc}, keep=600)
            return True
        if u.path == ui_v3.PREVIEW + "/landing" and self._v3_on():       # the signed-out page in v3, for the owner to look at
            self.send_shared(("page", "landing", "v3"), 200, landing_v3_page(), "text/html; charset=utf-8", keep=600)
            return True
        if u.path == ui_v3.PREVIEW and ui_v3.preview_value(ADMIN_TOKEN) and self._v3_owner(q):
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
            if q.get("off") in ("1", "true"):
                self.redirect("/#all-sports", cookies=(f"{ui_v3.COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax{secure}",))
                return True
            to = ui_v3.PREVIEW + "/landing" if q.get("to") == "landing" else "/#all-sports"
            self.redirect(to, cookies=(f"{ui_v3.COOKIE}={ui_v3.preview_value(ADMIN_TOKEN)}; Max-Age=2592000; Path=/; HttpOnly; SameSite=Lax{secure}",))
            return True
        return False

    def authed(self, token):
        # the admin link's ?token= still works; scripts send the X-Admin-Token header instead, so the token stays out
        # of URLs and logs (2026-10-10). Constant-time compare.
        import hmac
        tok = token or self.headers.get("X-Admin-Token") or ""
        return bool(ADMIN_TOKEN) and token_eq(tok, ADMIN_TOKEN)

    def do_POST(self):
        """Same failure handling as do_GET (audit 54: an exception here dropped the connection with no response)."""
        self._t0, self._c0 = time.time(), time.thread_time()   # bug sweep 2026-11-06 #26: per request, as do_GET (kept-alive
        self._sent = False                              # handler: server time was measured from the previous request)
        self._seo_index = False                         # seo-1210: a POST answer is never a public page
        REQUESTS_SEEN[0] += 1
        try:
            if ai_shield.enabled():
                ok, retry_after, reason = ai_shield.check(self.client_ip(), urlparse(self.path).path)
                if not ok and not self._shield_exempt(reason):
                    if reason == "cooldown":
                        return self.send(429, {"error": "Too many requests"}, headers={"Retry-After": str(retry_after)})
                    return self.send(404, {"error": "not found"})
            with smoke_ns.scope(self.smoke_member()):
                return self._do_post()
        except CLIENT_GONE:
            self.close_connection = True
        except Exception as e:
            self.close_connection = True                # an unread body would corrupt a kept-alive connection
            if self._sent:
                failure_body(e, urlparse(self.path).path)
                return
            return self.send(*failure_body(e, urlparse(self.path).path))

    def _do_post(self):
        u = urlparse(self.path)
        self._sess, self._renew = False, None           # per request (a kept-alive connection reuses this handler)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            self.close_connection = True
            return self.send(400, {"error": "bad Content-Length"})
        if u.path == "/account/demo":
            import reviewer_account
            return reviewer_account.handle_post(self, n)
        # The workspace has its own private-action allowlist. Outside it allow
        # only account deletion and local slip validation, never money or posts.
        demo = whop_auth._demo(self.cookie(whop_auth.COOKIE))
        if demo and (not u.path.startswith((WORKSPACE_API, UPGRADE_API))
                     and u.path not in ("/api/account/delete", "/api/slip_log")):
            self.close_connection = True
            return self.send(403, {"error": "demo_restricted"})
        if u.path == "/auth/apple/purchase":
            if smoke_ns.active() or self.load_test():
                self.close_connection = True
                return self.send(403, {"error": "unavailable"})
            if not studio_rate_ok(self.client_ip(), bucket=_APPLE_PURCHASE_HITS, limit=300):   # a mobile network is one address: each subscription has its own limit (apple_purchase)
                self.close_connection = True
                return self.send(429, {"error": "busy"}, headers={"Retry-After": "60"})
            import apple_purchase
            return apple_purchase.handle_post(self, n)
        if u.path == "/auth/apple/notify":              # Apple's own server: signed, and only ever makes us ask Apple again
            if not studio_rate_ok(self.client_ip(), bucket=_APPLE_NOTICE_HITS, limit=600):
                self.close_connection = True
                return self.send(429, {"error": "busy"}, headers={"Retry-After": "60"})
            import apple_purchase
            return apple_purchase.handle_post(self, n, notice=True)
        if u.path.startswith("/api/slip_studio/"):
            return self.studio_post(u.path, n)
        if reviews.handles_post(u.path):                # before POST_MAX: the photo upload is larger; each route caps its own body,
            if smoke_ns.active():                       # a smoke test never posts a public review (refused unread)
                self.close_connection = True
                return self.send(403, {"error": "not in the test namespace"})
            return reviews.handle_post(self, sys.modules[__name__], u.path, n)   # and refuses unread (members/same-origin first)
        if u.path == "/api/account/delete" and whop_auth.delete_on():      # delacct-1224; switched off it is an unknown route
            import account_delete
            return account_delete.handle_post(self, sys.modules[__name__], n)
        if u.path == "/api/landing_funnel":
            # lf-1222: the /start page's own click counter (same-origin beacon, anonymous daily totals only). It caps and reads its
            # own small body and always answers 204; the owner's load tests and the smoke-test namespace are never counted. Page
            # switched off: still 204, not counted - a 403 to pages left open would add up against a shared phone address (ai_shield)
            import landing_funnel
            on = seo.on() and seo.start_page_on() and seo.start2_on()
            return landing_funnel.handle_post(self, n, count=on and not (self.load_test() or smoke_ns.active()))
        if u.path == "/alerts/unsubscribe":
            if n > 512:
                self.close_connection = True
                return self.send(413, {"error": "request too large"})
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
            return self.send(*unsubscribe_page(form.get("m"), form.get("t"), confirm=True))
        if u.path == "/admin/test_ns/purge":             # smoke-test namespace: X-Admin-Token header only, checked before any body
            if not self.authed(None):
                self.close_connection = True
                return self.send(403, {"error": "forbidden"})
            if n:
                self.rfile.read(min(n, 4096))
                if n > 4096:
                    self.close_connection = True
            return self.send(200, smoke_ns_purge())
        if u.path == "/admin/dota/release_run":          # dr-1209: run the DOTA-REL-1 check now (wall clock only, one at a time)
            if not self.authed(None):                    # X-Admin-Token header only, checked before any body
                self.close_connection = True
                return self.send(403, {"error": "forbidden"})
            if n:
                self.rfile.read(min(n, 4096))
                if n > 4096:
                    self.close_connection = True
            return self.send(200, __import__("dota_release_run").start())
        if u.path == "/admin/dota/cal_legs_run":         # DOTA-CAL-1: export settled legs only (no look, no grading)
            if not self.authed(None):                    # X-Admin-Token header only, checked before any body
                self.close_connection = True
                return self.send(403, {"error": "forbidden"})
            if n:
                self.rfile.read(min(n, 4096))
                if n > 4096:
                    self.close_connection = True
            return self.send(200, __import__("dota_cal_run").start())
        if u.path in ("/admin/storage/backup_snapshot", "/admin/storage/backup_release"):   # esgaps-1211 (esports_backup.py):
            if not self.authed(None):                    # X-Admin-Token header only, checked before the body is read
                self.close_connection = True
                return self.send(403, {"error": "forbidden"})
            if n > 4096:
                self.close_connection = True
                return self.send(413, {"error": "request too large"})
            try:
                body = json.loads(self.rfile.read(n) or b"null")
            except ValueError:
                return self.send(400, {"error": "JSON body required"})
            return __import__("esports_backup").handle_post(self, u.path, body)
        if u.path == "/admin/storage/comparison_trim":   # storage-1123 E3: X-Admin-Token header only, checked before the body
            import storage_ops                           # is read; dry run unless the JSON body says "dry_run": false
            if not self.authed(None):
                self.close_connection = True
                return self.send(403, {"error": "forbidden"})
            if n > 4096:
                self.close_connection = True
                return self.send(413, {"error": "request too large"})
            try:
                body = json.loads(self.rfile.read(n) or b"null")
            except ValueError:
                return self.send(400, {"error": "JSON body required"})
            return self.send(*storage_ops.trim_comparison(body))
        # 2026-10-13 audit: the body was read before any check, as long as the client said (a 10 GB Content-Length was
        # read into memory). Every body here is small: over POST_MAX it is refused unread, members-only before reading.
        # Saved lineup batches contain up to twelve slips. All other routes keep
        # their existing small-body limit; state still authenticates before read.
        post_limit = 128 * 1024 if u.path in (WORKSPACE_API + "state", UPGRADE_API + "state") else POST_MAX
        desk_upload = u.path in (WORKSPACE_API + "desk", UPGRADE_API + "desk")
        if desk_upload:
            import workspace_desk
            post_limit = workspace_desk.MAX_BYTES
        if u.path in (WORKSPACE_API + "generate-view", UPGRADE_API + "generate-view"):
            # Exact live offer references only. Enforce the cap before reading a byte.
            import research_pool
            if research_pool.enabled():
                post_limit = research_pool.MAX_BYTES
        if n > post_limit:
            self.close_connection = True              # the unread body would corrupt a kept-alive connection
            return self.send(413, {"error": f"body over {post_limit} bytes"})
        if u.path.startswith(WORKSPACE_API) and self._workspace_on({k: v[0] for k, v in parse_qs(u.query).items()}):
            return self._workspace_api("POST", u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, n)
        if u.path.startswith(UPGRADE_API) and self._upgrade_on({k: v[0] for k, v in parse_qs(u.query).items()}):
            return self._workspace_api("POST", u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, n, prefix=UPGRADE_API)
        if desk_upload:
            # Neither prefix authorized this upload. Leave its body unread,
            # including on the generic form path used by the smaller routes.
            self.close_connection = True
            return self.send(403, {"error": "forbidden"}, headers=workspace_desk.HEADERS)
        if u.path == "/api/slip_log":
            # closeout2 copyval: the page's Copy slip waits for THIS answer and writes the clipboard only on {"ok": true}
            # (owner: validate first - a refused, failed or timed-out check leaves the clipboard untouched). One call
            # validates (slip_check: the server's own rules) and logs the copy (slips.py) - only a valid slip is logged.
            if not self.allowed():
                self.close_connection = True
                return self.send(401, {"error": "members_only"})
            body = self.rfile.read(n)
            # one member copying slips by hand never needs more; a loop can't grow slips_loaded.jsonl without limit
            if not self.load_test() and not studio_rate_ok(self.rate_key(), bucket=_SLIP_LOG_HITS, limit=SLIP_LOG_PER_MIN):
                return self.send(429, {"error": f"Too many copies - limit is {SLIP_LOG_PER_MIN} a minute. Wait a moment and try again."})
            try:
                d = json.loads(body)
                assert isinstance(d, dict) and isinstance(d.get("legs"), list) and 1 <= len(d["legs"]) <= 6
                assert all(isinstance(l, dict) for l in d["legs"]) and len(body) <= 20000
            except Exception:
                return self.send(400, {"error": "bad slip"})
            # PP_OPEN_LINK: "open": "prizepicks" asks for the lineup link of this checked slip (built only after the same
            # check); with the flag off the field is ignored and the answer is exactly the copy answer
            links = not demo and PP_OPEN_LINK and not android_member.native(self.headers)
            want = d.get("open") if links and d.get("open") in ("prizepicks", "underdog") else None
            # an Underdog slip (copy or open, flag on) also gets each line's own Underdog link after the same check
            udl = links and d.get("book") == "underdog"
            v = slip_check(d, link=want == "prizepicks" or udl)
            if not v["ok"]:                            # rejected on the server: not copied, nothing logged
                return self.send(409, {"ok": False, "error": "slip_has_unavailable_legs", "legs": v["legs"], "problems": v["problems"]})
            extra = {}
            if want == "prizepicks":
                if not v.get("pp_url"):                # a valid slip without a lineup link: nothing opened, nothing logged
                    return self.send(409, {"ok": False, "error": "no_prizepicks_link", "legs": [v.get("pp_reason") or "This slip can't be opened in PrizePicks"],
                                           "problems": []})
                extra = {"pp_url": v["pp_url"]}
            elif want == "underdog":
                if d.get("book") != "underdog":
                    return self.send(409, {"ok": False, "error": "not_underdog", "legs": ["Only Underdog slips open Underdog"], "problems": []})
                extra = {"open_url": pplink.UD_HOME}
            if udl:
                extra.update(ud_legs_open(v.get("ud_legs") or []))
            if demo or smoke_ns.active():              # checked like any copy, never logged
                return self.send(200, {"ok": True, "logged": False, **extra})
            try:
                new = slips.log_loaded(d)
            except ValueError:
                return self.send(400, {"error": "bad slip"})
            except Exception:                          # the log file failed: the slip itself is valid - still copied
                return self.send(200, {"ok": True, "logged": False, **extra})
            return self.send(200, {"ok": True, "duplicate": not new, **extra})
        if u.path == "/admin/ud_tail":                # PP_OPEN_LINK owner tail link (admin token only)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
            if not PP_OPEN_LINK or not self.authed(form.get("token")):
                return self.send(403, {"error": "forbidden"})
            return self.send(*admin_ud_tail(form))
        # bug sweep 2026-11-06 #25: a non-UTF-8 body is a 403 like any other bad form, not a 500 (strict decode raised)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
        if u.path != "/admin/closing" or not self.authed(form.get("token")):
            return self.send(403, {"error": "forbidden"})
        try:
            picklog.set_closing(int(form["id"]), float(form["closing"]))
        except (KeyError, ValueError):
            pass
        self.send_response(303)
        self.send_header("Location", "/admin?token=" + form.get("token", ""))
        self.send_header("Content-Length", "0")      # keep-alive needs an explicit length
        self.end_headers()

    def admin(self, q):
        if not self.authed(q.get("token")):
            return self.send(403, b"Forbidden", "text/plain")
        r = picklog.report()
        e = htmllib.escape
        tok = e(q.get("token") or "")                  # signed in by the X-Admin-Token header alone: no token in the URL (was a 500)

        def table(rows, cols):
            head = "".join(f"<th>{e(c)}</th>" for c in cols)
            body = "".join("<tr>" + "".join(f"<td>{e(str(x.get(c, '')))}</td>" for c in cols) + "</tr>" for x in rows)
            return f"<table><tr>{head}</tr>{body}</table>"

        def pct(rows):
            return [dict(x, printed=f"{x['printed']:.1%}", actual=f"{x['actual']:.1%}") for x in rows]

        def s(v):                                      # any stored value as escaped text; NULL = empty (2026-10-26 audit:
            return "" if v is None else e(str(v))      # a pick with no chance / line type / grade made the whole page a 500)

        def pc(v):
            return f"{v:.0%}" if isinstance(v, (int, float)) and math.isfinite(v) else ""

        picks = []
        for x in r["rows"]:
            x = collections.defaultdict(lambda: None, x)
            form = (f"<form method=post action=/admin/closing><input type=hidden name=token value='{tok}'>"
                    f"<input type=hidden name=id value={s(x['id'])}><input name=closing size=4 "
                    f"value='{s(x['closing_line'])}'><button>save</button></form>")
            picks.append(f"<tr><td>{s(x['id'])}</td><td>{s((x['logged_at'] or '')[:16])}</td><td>{s(x['player'])}</td>"
                         f"<td>{s(x['opponent'])}</td><td>{s(x['prop'])} {s(x['line'])} {s(x['line_type'])}</td>"
                         f"<td><b>{s(x['pick'])}</b> {s(x['grade'])} {pc(x['p_pick'])} {s(x['units'])}U</td>"
                         f"<td>{s(x['lambda'])}</td><td>{s(x['market'])}</td><td>{s(x['rec_hit'])}</td>"
                         f"<td>{s(x['status'])}</td><td>{s(x['actual'])}</td>"
                         f"<td>{'' if x['hit'] is None else ('HIT' if x['hit'] else 'miss')}</td>"
                         f"<td>{form}</td><td>{s(x['clv'])}</td><td>{s(x['requests'])}</td></tr>")
        page = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Pick log</title><style>body{{font:14px system-ui;background:#0b0e13;color:#e8ecf3;margin:16px}}
table{{border-collapse:collapse;margin:8px 0 20px}}td,th{{border:1px solid #252e3f;padding:4px 8px;text-align:left}}
th{{color:#8b95a8}}input{{background:#1a2130;color:#e8ecf3;border:1px solid #252e3f}}.k{{color:#8b95a8}}
.scroll{{overflow-x:auto}}</style>
<h2>Phase 10 - real lines</h2>
<p><span class=k>Logged</span> {r['total']} · <span class=k>open</span> {r['open']} · <span class=k>settled</span> {r['settled']}
 · <span class=k>void</span> {r['void']} · <span class=k>hit rate</span> {'' if r['hit_rate_all'] is None else f"{r['hit_rate_all']:.1%}"}
 · <span class=k>CLV avg</span> {r['clv_avg']} ({r['clv_n']} lines, {'' if r['clv_positive'] is None else f"{r['clv_positive']:.0%} positive"})
 · <span class=k>units net (flat ±1, not payout-adjusted)</span> {r['units_net_flat']}</p>
<p>Hit rate uses {r.get('scored', r['settled'])} records with a known outcome. Calibration tables use {r.get('calibration_scored', r['settled'])} records with both an outcome and a valid saved probability. Missing outcomes: {r.get('missing_outcome', 0)}; missing/invalid probabilities: {r.get('missing_probability', 0)}. All records remain in the log.</p>
<h3>Printed % vs actual (settled)</h3>{table(pct(r['by_printed_pct']), ['bucket', 'n', 'printed', 'actual'])}
<h3>By units</h3>{table(pct(r['by_units']), ['bucket', 'n', 'printed', 'actual'])}
<h3>Picks (newest first) - enter Underdog's closing line for CLV</h3><div class=scroll><table>
<tr><th>#</th><th>logged</th><th>player</th><th>vs</th><th>line</th><th>pick</th><th>λ</th><th>market</th><th>last10</th>
<th>status</th><th>actual</th><th>result</th><th>closing</th><th>CLV</th><th>asks</th></tr>{''.join(picks)}</table></div>"""
        return self.send(200, page.encode(), "text/html; charset=utf-8")


def unsubscribe_page(member, token, confirm=False):
    """One-tap alert unsubscribe from a Whop message (workspace_alerts.unsub_url). GET shows a button (link previews and prefetch
    never unsubscribe anyone); POST with the same signed token turns delivery off. A bad or missing token changes nothing."""
    import workspace_alerts, workspace_api
    esc = htmllib.escape
    shell = ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
             "<title>Prop Grader alerts</title><style>body{background:#000;color:#eee;font:16px/1.5 system-ui,sans-serif;margin:0;padding:24px;max-width:520px}"
             "button{min-height:44px;padding:0 18px;border-radius:8px;border:1px solid #f5c842;background:#f5c842;color:#000;font-weight:600}"
             "p{color:#bbb}</style>__NEXT__</head><body><h1>Grader alerts</h1>{}</body></html>")
    shell = shell.replace("__NEXT__", "<style>" + web_file("public-next.css").decode("utf-8") + "body{padding:24px;max-width:520px}</style>" if ui_next_default() else "")
    if not workspace_alerts.unsub_ok(member, token):
        return 400, shell.replace("{}", "<p>This link is not valid. Turn alerts off in Prop Grader under Alerts.</p>").encode(), "text/html; charset=utf-8"
    if not confirm:
        body = (f"<p>Stop background alerts for this account? Live highlight on the research screen is not affected.</p>"
                f"<form method=post action='/alerts/unsubscribe'><input type=hidden name=m value='{esc(member, quote=True)}'>"
                f"<input type=hidden name=t value='{esc(token, quote=True)}'><button type=submit>Stop alerts</button></form>")
        return 200, shell.replace("{}", body).encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"}
    workspace_alerts.subscription(workspace_api.data_dir(), member, False)
    return 200, shell.replace("{}", "<p>Done. Background alerts are off for this account. You can turn them back on in Prop Grader under Alerts.</p>").encode(), \
        "text/html; charset=utf-8", {"Cache-Control": "no-store"}


# owner 2026-11-05 ("why do i have to turn them on in render"): the remaining-brief surfaces passed tests, review and the 700-member
# load test, so the running server turns them ON unless Render says otherwise ("0"/"off" = off). Set only when the process runs as
# the server, never on import, so tests keep their explicit flag-off checks. SCOUT_UI_TOKENS (gold design) stays off: owner keeps the blue.
# The list itself, with what each one does, is scout_flags/__init__.py (one list for both Render services).
DEFAULT_ON = scout_flags.names(scout_flags.WEB, when=scout_flags.START)
# NOT default-on (owner 2026-11-05, "dont turn on letter containment"): SCOUT_LETTER_CONTAINMENT stays OFF, so CS2 / LoL letters
# show exactly as before. CS2_MAP_WEIGHTED stays OFF (shadow only); SCOUT_CAL_CHANCE / SPORTS_CHANCE_CAL stay OFF.
# SCOUT_BOOK_DABBLE (owner 2026-11-05, "simply code it we are partnered"): api.dabble.com answered 200 without credentials, so it is
# on like Sleeper. Betr (401 + location check), ParlayPlay (Cloudflare 403) and Boom (app only) are blocked in book_providers.json and
# have no flag.
# ec-1 calibrated printed chance (SCOUT_CAL_CHANCE) is OFF by default again: owner 2026-11-05 after go-live, "yeah you've
# ruined the grader". Render SCOUT_CAL_CHANCE=1 turns it back on; the layer and its artifact stay in the code.


def apply_default_flags(env=os.environ):
    scout_flags.apply(scout_flags.WEB, env, when=scout_flags.START)     # the Render-only rows: live_offer_controls, before the imports


def apply_container_cache_limits():
    """Leave room for the LoL and learning children on the existing 2 GB instance.

    Cache misses use the same disk-backed data/calculation. No model or record changes.
    Smaller operator-configured budgets remain smaller; larger containers are unchanged.
    """
    import membudget
    limit = membudget.process_memory().get("container_limit_mb")
    if limit and limit <= 2300:
        bo3._MEM.cap_mb(75)
        bo3._TMEM.cap_mb(40)
        cs2_scout._CONTEXT.cap_mb(60)
        import hltv_source            # the HLTV-only data client's cache (2026-12-05): BO3.gg's caches stay empty on it
        hltv_source._MEM.cap_mb(75)


if __name__ == "__main__":
    import start_order                                # start-1223: what waits its turn after a start, and the stop (SIGTERM)
    start_order.on_signal()
    apply_default_flags()
    apply_container_cache_limits()
    __import__("hs_cache").install()                 # headshot distributions kept in memory, same numbers; rollback SCOUT_HS_CACHE=0
    __import__("short_turns").start()                 # turns-1223 (SCOUT_TURNS=0 = as before): no thread holds the others up for a second
    __import__("membudget").tune_allocator()          # before any thread starts (2026-10-18 out-of-memory fix)
    import cs2_holds
    cs2_holds.apply_namesake_switch()                 # audit 2026-11-28; ON by default since 2026-12-20 (CS2_NAMESAKE_REFUSE=0 rolls back)
    import board_handoff
    import workspace_api
    board_handoff.expect()                            # a board asked for in the first second waits for the file of the last process
    if whop_auth.delete_on():                         # delacct-1224: a deletion the last process did not finish
        __import__("account_delete").begin(sys.modules[__name__])
    # the port first: /health and the pages answer while everything below begins
    ThreadingHTTPServer.request_queue_size = 2048     # accept hundreds of connections at once
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    __import__("orderly_stop").door(srv.server_address[1])

    def _serve():
        try:
            srv.serve_forever()
        finally:
            start_order.ASKED.put("the server loop ended")
    threading.Thread(target=_serve, daemon=True, name="http").start()
    print(f"cs2_scout running on {HOST}:{PORT} - open http://localhost:{PORT}  (Ctrl+C to stop)", flush=True)
    board_handoff.load(DATA_DIR)                      # the boards of the process before this one, while they are honest
    try:
        import boot_boards
        boot_boards.configure(DATA_DIR)
    except Exception:
        pass
    # sw-1 (SCOUT_SITE_WATCH, on unless "0"): the watch over both services: judges what they report about themselves every 5 minutes,
    # repairs a hung LoL / Dota worker or a missed settling run (SCOUT_SITE_WATCH_REPAIR), keeps what is wrong in site_watch.json.
    # Not one of the steps in `later`: it writes this start down now, and a site that keeps restarting never gets to the end of them
    try:
        __import__("site_watch").start(sys.modules[__name__], ready=lambda: WARM_START["finished"])
    except Exception:                                 # the watch never keeps the site from starting
        traceback.print_exc()

    # At once: what a member's first screen or its prices need. Everything else waits its turn in `later` (start_order.Queue).
    later = start_order.Queue()
    # speed-1222 (SCOUT_BOARD_READY): the NBA / NFL answers stay made in the background, from the first second after a start
    later.add("nba-nfl", threading.Thread(target=__import__("workspace_ready").warm_forever, args=(sys.modules[__name__], __import__("workspace_api")._league_board),
                                          daemon=True, name="board-ready-warm"),
              done=lambda: __import__("workspace_ready").first_made(sys.modules[__name__]), most=90)
    threading.Thread(target=board_forever, daemon=True, name="underdog-board").start()     # the last CS2 grades from disk, the first pass after 20 s
    # Dota PrizePicks: the grader's own partner-API read on its own timer (dota_pp_direct): board + line history stay current
    # with nobody on the Dota board. Reads only while SCOUT_DOTA_ENABLED=1 and SCOUT_DOTA_PP_DIRECT is on.
    threading.Thread(target=__import__("dota_pp_direct").poll_forever, daemon=True, name="dota-pp-direct-poll").start()
    try:                                              # extra book providers' one poller (no-op with every SCOUT_BOOK_* off)
        import book_providers, novig_quotes, market_column
        if market_column.enabled() and ui_v3.ui_v3_default():
            novig_quotes.arm()
        import workspace_sports
        book_providers.KALSHI_LIVE = lambda: workspace_sports.kalshi_live(sys.modules[__name__])
        book_providers.start(workspace_api.data_dir())
    except Exception:
        traceback.print_exc()
    # LoL data center: one supervised low-priority child process (line archive + Leaguepedia), 90 s after the start
    threading.Thread(target=lol_center_supervise, daemon=True, name="lol-center").start()
    # spent-1223 (SCOUT_SPENT): copies made from a board that has been replaced leave memory within half a minute, not when somebody asks again
    threading.Thread(target=__import__("spent").run_forever, args=(sys.modules[__name__],), daemon=True, name="spent-copies").start()
    threading.Thread(target=cpumap.run_forever, daemon=True, name="cpu-map").start()       # from the first second: it shows what the start costs
    try:                                              # ec-1: when this artifact first went live (the record maps forecasts
        esports_cal.mark_live(DATA_DIR)               # logged after it at the calibrated chance; earlier ones stay as logged)
    except Exception:
        traceback.print_exc()

    # One after another from here: the boards of the other sports, pictures, what members open next, then the server's own work.
    later.add("other boards", lambda: start_order.boards_with_games(sys.modules[__name__]), most=60)
    later.add("pictures", lambda: start_order.pictures(sys.modules[__name__]), most=30)
    # board-instant 1222 (SCOUT_BOARD_WARM_BOOT): the small first pages come with the boards above; this makes the ones still missing (CS2, LoL,
    # a sport whose board was not there yet), one at a time. No outside read, no picture download; "0" = the step ends at once.
    later.add("first-pages", threading.Thread(target=__import__("board_first").warm_boot, args=(sys.modules[__name__], workspace_api._first_board),
                                              daemon=True, name="board-first-warm"), most=20)
    # boards-1223 (SCOUT_LEAGUES_READY): the other leagues' finished answers, one thread, one league at a time, only while the app is read
    # A proof can expire even before the normal 45 s refresh. Start after previews, before CS2 research and player search.
    # Until CS2 startup finishes, warm_once only renews leagues members opened.
    later.add("leagues-ready", threading.Thread(target=__import__("league_ready").warm_forever,
                                                args=(sys.modules[__name__], workspace_api._ready_board, workspace_api._league_snapshot),
                                                kwargs={"ready": lambda: WARM_START["finished"]}, daemon=True, name="leagues-ready"), most=1)
    # matchid tables, then the moneyline refreshers: their own thread, failures isolated
    later.add("research", threading.Thread(target=start_research, daemon=True, name="research"), most=45)
    later.add("player search", lambda: hltv.search_players("a"), most=5)      # loads the HLTV player-search index in the background
    later.add("warm-start", threading.Thread(target=warm_start, daemon=True, name="warm-start"), done=lambda: WARM_START["finished"], most=120)
    # ab-warm-1210 (SCOUT_AUTOBUILD_WARM): Auto-build's shared slip table / CS2 pool / EV gate built in the background after boot and kept
    # warm, so the first member's Auto-build is not the one that pays ~20 s. Its own daemon thread: /health never waits for it.
    later.add("autobuild-warm", threading.Thread(target=__import__("workspace_api").autobuild_warm_forever, args=(sys.modules[__name__],), daemon=True, name="autobuild-warm"),
              done=lambda: workspace_api.AUTOBUILD_WARM["boot_done"] or not workspace_api.autobuild_warm_on(), most=90)
    # Dota line capture + frozen pre-match forecasts: one supervised low-priority worker process (dota_forecast_worker), never
    # on a member request. SCOUT_DOTA_FORECAST_JOB=1 only; off = no thread, no process, no read, no write.
    if os.environ.get("SCOUT_DOTA_FORECAST_JOB") == "1":
        later.add("dota-forecast", threading.Thread(target=__import__("dota_forecast_worker").supervise, daemon=True, name="dota-forecast"), most=1)
    if os.getenv("SCOUT_ROLE_AVERAGES", "1") == "1":
        later.add("role-averages", threading.Thread(target=__import__("role_context").refresh_forever,
                                                    args=(sys.modules[__name__],), daemon=True, name="role-averages"), most=30)
    if PRELOAD:
        later.add("preload", threading.Thread(target=preload_forever, daemon=True, name="preload"),        # cleans up first
                  done=lambda: PRELOAD_STATUS["last_pass"], most=180)
        later.add("settle", threading.Thread(target=settle_forever, daemon=True, name="settle"),           # own cadence (audit 2026-11-28)
                  done=lambda: PRELOAD_STATUS.get("settle_last_pass"), most=60)
        # settle-2399658 (2026-12-20): one-time committed correction of one match's settlements (SCOUT_SETTLE_2399658=0 = off)
        later.add("settle-2399658", threading.Thread(target=__import__("settle_2399658").run_once, daemon=True, name="settle-2399658"))
    else:
        later.add("cleanup", threading.Thread(target=cleanup, daemon=True, name="cleanup"))

    def _pack_cache():   # one-time: old per-file cache -> one packed file (same data, ~1/3 the disk)
        try:
            import kvstore
            n = kvstore.migrate()
            STORAGE["migrated_files"] = n
        except Exception:
            traceback.print_exc()
    later.add("pack-cache", threading.Thread(target=_pack_cache, daemon=True, name="pack-cache"))
    import workspace_alerts
    # potd-1 (SCOUT_POTD): the Pick of the Day pass - chooses, freezes and settles each sport's POTD from the boards' own snapshots,
    # every few minutes, never on a member request (the route reads the frozen store only). Off = the thread idles.
    later.add("potd", lambda: __import__("potd").start(sys.modules[__name__], ready=after_start(lambda: len(__import__("research_index")._STATUS) >= 6, 600)), most=20)
    later.add("alerts", lambda: workspace_alerts.start(sys.modules[__name__]), done=lambda: False, most=15)     # its first round reads every board
    later.add("bell", lambda: __import__("bell_feed").start(sys.modules[__name__]), done=lambda: False, most=5)  # changelog-bell-1220: board-drop pass (idles unless SCOUT_WB_ALERTS)
    if os.environ.get("SCOUT_RESEARCH_1220") != "0" and ui_v3.ui_v3_default():
        later.add("research-index", threading.Thread(target=research_index_start, args=(sys.modules[__name__],),
                                                     daemon=True, name="research-index"), most=1)
    # continuous learning (learning.py): measures settled matches every 15 min - shadow only, never touches grading
    later.add("learning", threading.Thread(target=learning_forever, daemon=True, name="learning"), most=1)       # one cycle at a time (#18)
    # sa-1221 self-audit (SCOUT_SELF_AUDIT, on unless "0"): the extreme-chance audit every 3 h on this service (never while the
    # sports scheduler runs grades-daily / model-forward); a flagged row is held from members until an audit reads it clean
    later.add("self-audit", lambda: __import__("self_audit").start(sys.modules[__name__], ready=after_start(lambda: __import__("potd").STATUS["passes"], 900)))
    # lc-1: the CS2 / LoL letter containment check, its own thread (reads the stored P1 export and the LoL worker's
    # learning.json every 6 h; requests only read the cached state)
    later.add("letter-containment", lambda: letter_containment.start(sys.modules[__name__], DATA_DIR))
    # pgn-1 pre-game news archive (pregame_news/cs2_picks.py): its own thread reads the pick log read-only every 10 min
    # and archives the roster facts each forecast saw - research only, nothing on a request path (PREGAME_NEWS=0 = off)
    later.add("pregame-news", lambda: __import__("pregame_news.cs2_picks").cs2_picks.start(Path(picklog.DB).parent))
    # storage-1123 rot-1: the comparison log rotates into verified gzip segments on /data (its own thread; never a request)
    later.add("storage-rotation", lambda: __import__("storage_ops").start())
    later.start()
    try:
        start_order.wait_for_stop()
    except KeyboardInterrupt:
        sys.exit(0)
    start_order.stop(sys.modules[__name__], DATA_DIR)
