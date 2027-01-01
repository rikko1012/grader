"""Prop Grader Sports API service - its OWN process (and, in production, its own Render web service), so no esports request
thread ever executes sports work (owner brief 2; foundation measured +51% esports p99 with sports in-process).

    python -m sports.service [--host 0.0.0.0] [--port $PORT]

Serves sports/web.py's ROUTES. Every route needs a verified st1 token (sports/authtoken.py) minted by the esports
server after ITS server-side paid-member check; the token arrives as "Authorization: Bearer ..." (browser, CORS) or from
the esports gateway (proxy mode). The only unauthenticated path is GET /api/sports/health (no data). Admin ops:
GET /api/sports/admin/ops (token role admin, or X-Admin-Token == ADMIN_TOKEN). Same auth: GET /api/sports/admin/ro1_summary
(ro-1 shadow recorder counts; SPORTS_OPS_RO1_SUMMARY=0 removes it) and GET
/api/sports/admin/switches (default switches, on / off). Every other admin path needs a token of role admin.

Resource limits (environment, defaults):
  SPORTS_SERVICE_THREADS   32    concurrent requests; beyond that a request waits SPORTS_SERVICE_QUEUE_MS (200 ms)
                                 for a slot, then gets an immediate 503 sports_busy (never an unbounded thread pile)
  SPORTS_REQUEST_BUDGET_S  4     hard per-query budget (SQLite progress handler) and single-flight wait
  SPORTS_DB_POOL           4     read-only store connections at once (web.store_ro)
  SPORTS_BODY_MAX          65536 POST body cap (refused unread above it)
  SPORTS_ALLOWED_ORIGINS   ""    comma list of browser origins allowed by CORS (e.g. https://cs2-scout.onrender.com);
                                 a request whose Origin is not listed is refused 403 before any work
  SPORTS_SERVICE_MAX_MB    900   RSS ceiling: above it the service stops accepting work (503) and exits for a restart
                                 after in-flight requests finish (Render restarts it)
Worker side: this process runs the SCHEDULE (schedule()) as CHILD processes, never in a request thread: long-running
children (ingestion loop, assistant runner, lab runner; restarted with jittered exponential backoff) and periodic jobs
(snapshot prebuild, slip spool ingest, slip settlement; each with a timeout). Children write the store / their own
databases; this process only reads.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import random
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import scout_flags
from offer_contracts import android_member

if __name__ == "__main__" and len(sys.argv) == 1:       # the service itself, not one of its jobs: see service_life.claim
    from . import service_life
    service_life.claim()

from . import authtoken, flags, member_delete, research_recorders, service_life, web

VERSION = "svc-1"


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return int(default)


THREADS = max(2, _int("SPORTS_SERVICE_THREADS", "16"))     # Starter (512 MB / 0.5 CPU)
QUEUE_S = _int("SPORTS_SERVICE_QUEUE_MS", "200") / 1000.0
BODY_MAX = _int("SPORTS_BODY_MAX", "65536")
from . import scheduler as _plan                        # noqa: E402 - plan size only (no job is started here)
# service drain-and-restart ceiling: Starter 160 MB, Standard (>= 1.5 GB, 2026-10-25) 400 MB; children <= budget
MAX_MB = _int("SPORTS_SERVICE_MAX_MB", "400" if _plan.standard() else "160")
STATS = {"requests": 0, "errors_5xx": 0, "rejected_busy": 0, "unauthorized": 0, "forbidden_origin": 0,
         "health_bypass": 0, "inflight": 0, "peak_inflight": 0, "ms_total": 0.0, "started": time.time()}
_SLOCK = threading.Lock()
# A count alone cannot distinguish a comparison-reader lock from a failed board.
# Keep only fixed routes, status, allowlisted reason and time. No request details.
_RECENT_5XX = []
_FAILURE_CODES = frozenset(("workload_store_busy_or_unavailable", "board_unavailable",
                            "board_not_ready", "sports_busy", "sports_store_not_ready",
                            "record_not_ready", "record_wrong_store",
                            "coverage_summary_unavailable", "model_snapshot_not_ready",
                            "sports_auth_not_configured", "sports_unavailable",
                            "gradecore_export_not_built", "export_exceeds_download_budget"))


def _failure_summary(path, code, body):
    route = path.partition("?")[0]
    if route not in web.ROUTES and route not in ("/api/sports/health", "/api/sports/admin/ops"):
        route = "other"
    if isinstance(body, (bytes, bytearray)) and len(body) <= 1024:
        # dispatch returns serialized JSON. Fall back on the route category
        # for binary responses and malformed JSON without storing either.
        try:
            body = json.loads(body)
        except (ValueError, TypeError, RecursionError):
            body = None
    error = body.get("error") if isinstance(body, dict) else None
    reason = error if isinstance(error, str) and error in _FAILURE_CODES else "other"
    return {"path": route, "status": int(code), "reason": reason, "at": int(time.time())}



_STATE = {"draining": False}
_PATHS = {}                                             # thread id -> path being served (named in the exit record)
TRIM_FRAC = 0.8                                         # malloc_trim when RSS passes this share of MAX_MB (<= 1/min)
# sched-sweep-1212 (memory): live 2026-12-12 the service's own RSS ran a 250-320 MB sawtooth under steady member traffic
# (4,129 requests in 1,012 s) and was restarted at 427.8 MB (two /offers/moves requests on a ~320 MB base, before
# f08a9ae3's moves fix). The bounded caches it holds add up to ~100-150 MB at most (sports/RUNBOOK.md, this sweep's
# breakdown); trims above 320 MB freed 25-83 MB at a time, i.e. freed heap the allocator kept. As the esports server has
# done since 2026-10-18 (membudget.tune_allocator): at most ARENA_MAX glibc arenas (SPORTS_SERVICE_ARENA_MAX, 0 = glibc's
# default) and a malloc_trim every TRIM_EVERY_S whatever the RSS (SPORTS_SERVICE_TRIM_EVERY_S, 0 = only above
# TRIM_FRAC as before), plus one last trim before a drain-and-restart. No response, data or computation changes; no-op
# off glibc. The saving is NOT measured (no glibc here): the next rss_high / exit record's `malloc` block (mallinfo2:
# in use vs free-but-held) says how much of the RSS is retained heap.
ARENA_MAX = _int("SPORTS_SERVICE_ARENA_MAX", "2")
TRIM_EVERY_S = float(_int("SPORTS_SERVICE_TRIM_EVERY_S", "60"))
ALLOC = {"arena_max": None, "platform": None, "trims": 0, "last_trim_freed_mb": None}
# svc-1220 (SVC-1, live 2026-12-17/18: four rss_over_max exits at 405.7-420.9 MB while serving expansion/record /
# expansion/board / newsports/board; rss_tail swung 302.7 -> 403.9 -> 302.7 MB inside a minute): the watchdog drained
# and exited on the FIRST 5 s sample over MAX_MB after one trim, so a request peak that clears in seconds cost a restart
# (children killed, the post-boot backlog). Now an exit needs OVER_SAMPLES consecutive samples over MAX_MB, each taken
# after gc.collect() + malloc_trim (only on that path, never every 5 s) - default 3 = ~10-15 s sustained. A HARD ceiling
# still exits on one sample: HARD_FRAC x MAX_MB (1.25 x 400 = 500 MB on Standard), so a real leak restarts as before and
# the container is never put at OOM risk: service 500 + child budget 1,200 + collector lane 144 = 1,844 MB < 2,048 MB.
# Rollback: SPORTS_SERVICE_OVER_SAMPLES=1 (the exit on the first sample over MAX_MB, as before). draining is set only
# at the exit decision (no request is refused while the peak is merely being watched).
OVER_SAMPLES = max(1, _int("SPORTS_SERVICE_OVER_SAMPLES", "3"))
HARD_FRAC = 1.25
WATCH = {"over_run": 0, "transient_peaks": 0, "last_transient_mb": None}
BUSY_RESPONSE = (b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: 23\r\n"
                 b"Retry-After: 2\r\nConnection: close\r\n\r\n{\"error\":\"sports_busy\"}")


def rss_mb():
    try:
        import resource                                 # POSIX (Render)
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * resource.getpagesize() / 1e6
    except Exception:                                   # noqa: BLE001
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("a", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in
                        ("PeakWS", "WS", "q1", "q2", "q3", "q4", "pf", "ppf")]
        k32, ps = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        m = PMC()
        m.cb = ctypes.sizeof(PMC)
        ps.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(m), m.cb)
        return m.WS / 1e6
    except Exception:                                   # noqa: BLE001
        return None


# ------------------------------------------------------------------------------- security headers (switches, off = none)
# Same contract as server.py csp_headers (duplicated on purpose: this process imports no root module): SCOUT_CSP unset / "0"
# = no header, "report" = Content-Security-Policy-Report-Only, "1" = enforced; frame-ancestors from SCOUT_FRAME_ANCESTORS
# (Whop frames the member pages, so never an X-Frame-Options header); SCOUT_HSTS=1 adds Strict-Transport-Security. This
# service answers JSON to the member page on another origin, so the default policy is the strict API shape.
CSP_MODES = {"1": "Content-Security-Policy", "true": "Content-Security-Policy", "on": "Content-Security-Policy",
             "yes": "Content-Security-Policy", "report": "Content-Security-Policy-Report-Only"}
CSP_FRAME_ANCESTORS_DEFAULT = "'self' https://whop.com https://*.whop.com"
CSP_POLICY_DEFAULT = "default-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"


def _csp_list(value, default=""):
    items = (value or "").replace(",", " ").split()
    return " ".join(items) if items else default


def csp_headers(env=None):
    """-> [(header, value), ...] the SCOUT_CSP / SCOUT_HSTS switches ask for; [] with both off."""
    env = os.environ if env is None else env
    out = []
    name = CSP_MODES.get((env.get("SCOUT_CSP") or "").strip().lower())
    if name:
        policy = _csp_list(env.get("SCOUT_CSP_POLICY")) or CSP_POLICY_DEFAULT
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


# ------------------------------------------------------------------------------- shared encoded bodies (gzip + ETag)
GZIP_MIN = 1024
ENC_MAX_ENTRIES = 32
ENC_MAX_BYTES = _int("SPORTS_GZIP_CACHE_MB", "12") * 1_000_000     # Starter: 12 MB of gzip copies
_ENC = {}                                               # etag -> gzip bytes (insertion order = age)
_ENC_FLIGHT = {}
_ENC_LOCK = threading.Lock()
ENC_STATS = {"gzip_built": 0, "gzip_served": 0, "identity_served": 0, "not_modified": 0, "bytes_out": 0}


def etag_of(body):
    return '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'


def etag_matches(header, etag):
    if not header:
        return False
    gz = etag[:-1] + '-gz"'
    for t in header.split(","):
        t = t.strip()
        if t.startswith("W/"):
            t = t[2:]
        if t in (etag, gz, "*"):
            return True
    return False


def gzipped(etag, body):
    """The gzip copy of a body, made ONCE per ETag (single-flight: simultaneous misses wait for one compression)."""
    with _ENC_LOCK:
        hit = _ENC.get(etag)
        if hit is not None:
            return hit
        ev = _ENC_FLIGHT.get(etag)
        leader = ev is None
        if leader:
            ev = _ENC_FLIGHT[etag] = threading.Event()
    if not leader:
        ev.wait(5)
        with _ENC_LOCK:
            hit = _ENC.get(etag)
        return hit if hit is not None else gzip.compress(body, 6)
    try:
        gz = gzip.compress(body, 6)
        with _ENC_LOCK:
            ENC_STATS["gzip_built"] += 1
            _ENC[etag] = gz
            while len(_ENC) > ENC_MAX_ENTRIES or sum(len(v) for v in _ENC.values()) > ENC_MAX_BYTES:
                _ENC.pop(next(iter(_ENC)))
        return gz
    finally:
        with _ENC_LOCK:
            _ENC_FLIGHT.pop(etag, None)
        ev.set()


def accepts_gzip(header):
    for part in (header or "").lower().split(","):
        name, _, q = part.strip().partition(";")
        if name.strip() in ("gzip", "*") and q.strip() not in ("q=0", "q=0.0", "q=0.00", "q=0.000"):
            return True
    return False


def allowed_origins():
    return {o.strip().rstrip("/") for o in os.environ.get("SPORTS_ALLOWED_ORIGINS", "").split(",") if o.strip()}


# ----------------------------------------------------------------------------------------------- feed freshness
_OPS = {"t": 0.0, "v": None}


def feed_state():
    """Per platform: newest offer sighting (last_seen_at / observed_at) and its age; store size. Cached 60 s."""
    if _OPS["v"] is not None and time.time() - _OPS["t"] < 60:
        return _OPS["v"]
    out = {"store_mb": None, "platforms": {}}
    try:
        with web.store_ro(budget_s=10) as con:
            # drain-1119: archive manifest totals only (a small table), FIRST - the former archive.stats() COUNT of
            # every hot offer walked the whole offer index after the sightings query under this 10 s budget and was
            # interrupted with it, so ops never showed archive numbers (feeds.error "Busy"). The pass's own progress
            # (rows moved, scan seconds, remaining estimate) is archive.last_pass below - a file, no query.
            from . import archive
            out["archive"] = archive.stats(con, hot=False)
            rows = con.execute(web.store.FEED_SIGHTINGS_SQL).fetchall()
        now = time.time()
        for plat, last in rows:
            age = None
            try:
                from datetime import datetime
                age = round((now - datetime.fromisoformat(str(last).replace("Z", "+00:00")).timestamp()) / 60, 1)
            except Exception:                           # noqa: BLE001
                pass
            out["platforms"][plat] = {"last_seen": last, "age_min": age}
    except FileNotFoundError:
        out["store"] = "not_created"
    except Exception as e:                              # noqa: BLE001
        out["error"] = type(e).__name__
    try:                                                # arbfresh-1130: is the books job reading (owner / admin only)?
        from . import scheduler
        from .books import store as book_store, worker as book_worker
        bdb = book_store.connect()
        try:
            out["books_worker"] = book_worker.ops_state(bdb, job=scheduler.JOBS.get("books"))
        finally:
            bdb.close()
    except Exception as e:                              # noqa: BLE001 - ops never fails on it
        out["books_worker"] = {"error": type(e).__name__}
    try:                                                # how far the latest archive pass got (a killed one included)
        from . import archive
        last = archive.last_pass()
        if last is not None:
            out.setdefault("archive", {})["last_pass"] = last
    except Exception:                                   # noqa: BLE001
        pass
    try:                                                # the disk the Starter plan pays for (alerts at 80 / 90 %)
        import shutil
        from . import config
        du = shutil.disk_usage(config.DATA_DIR)
        out["disk"] = {"total_mb": round(du.total / 1e6), "used_mb": round(du.used / 1e6),
                       "used_pct": round(100.0 * du.used / du.total, 1)}
    except (OSError, ValueError):
        pass
    try:
        from . import storage_inventory
        out.update(storage_inventory.sample(config.DATA_DIR))
    except (OSError, ValueError):
        # A fallback walk can hide this error and publish a false reserve.
        out["storage_incomplete"] = True
    else:
        try:
            from .worker import store_cap_detail
            d = store_cap_detail(float(os.environ.get("SPORTS_STORE_MAX_MB", "1500")),
                                 largest_mb=out["largest_file"]["mb"])
            out["store_cap"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in d.items()}
        except Exception:                               # noqa: BLE001 - ops never fails on it
            pass
    _OPS.update(t=time.time(), v=out)
    return out


ALERT_RULES = {                                         # sports/RUNBOOK.md section 9 - thresholds in one place
    "feed_stale_min": float(os.environ.get("SPORTS_ALERT_FEED_STALE_MIN", "45")),     # pick'em feeds: 10-min cadence
    "kalshi_stale_min": float(os.environ.get("SPORTS_ALERT_KALSHI_STALE_MIN", "150")),  # Kalshi: hourly (Starter)
    # No fixed default tied to the former small disk. Explicit lower thresholds
    # remain supported; otherwise warn at 80% of the actual ingestion cap.
    "store_warn_mb": float(os.environ["SPORTS_ALERT_STORE_MB"]) if "SPORTS_ALERT_STORE_MB" in os.environ else None,
    "rss_warn_frac": 0.8,
}


# turns-1223: the limits of the "no success for ..." page and the "waiting for ..." warning of a job whose normal turn on this
# one CPU is longer than the general 30 min. sheets (every 5 min on paper) had 37-42 min between good runs in every replay of
# Dec 23 and paged all day; 60 min means that something is wrong. SPORTS_ALERT_SHEETS_STALE_S changes it.
JOB_STALE_S = {"sheets": 3600.0}
BOOT_GRACE_S = 900.0        # after a start a job that has not run yet is not late before one cadence, at most this


def _job_limit(name, general):
    try:
        own = float(os.environ.get(f"SPORTS_ALERT_{name.upper().replace('-', '_')}_STALE_S") or JOB_STALE_S.get(name) or 0)
    except ValueError:
        own = JOB_STALE_S.get(name) or 0
    return max(general, own)


def alerts(o):
    """-> [{"level": "page"|"warn", "code", "detail"}] from an ops() snapshot. Pure function (tested)."""
    out = []
    imports = o.get("new_sports_import")
    if isinstance(imports,dict):
        queued, age = imports.get("pending"), imports.get("oldest_s")
        report = imports.get("last_pass")
        if (type(queued) is int and queued>0 and type(age) is int and age>600
                or isinstance(report,dict) and report.get("errors")):
            out.append({"level":"warn","code":"sport_history_delivery_delay",
                        "detail":{"pending":queued,"oldest_s":age,
                                  "errors":report.get("errors") if isinstance(report,dict) else None}})
        sizes = imports.get("storage")
        for name,size in list(sizes.items())[:16] if isinstance(sizes,dict) else ():
            if not isinstance(size,dict):
                continue
            used,limit = size.get("file_mib"),size.get("limit_mib")
            if type(used) in (int,float) and type(limit) in (int,float) and limit>0 and used>=.80*limit:
                out.append({"level":"warn","code":"history_file_near_limit",
                            "detail":{"store":name, "file_mib":used,"limit_mib":limit}})
    new_history=o.get("new_sports_history")
    if new_history and new_history.get("state") != "scheduled":
        out.append({"level":"warn","code":"new_sports_history_attention",
                    "detail":{"state":new_history.get("state"),"jobs":[
                        {"sport":j["sport"],"kind":j["kind"],"state":j["state"],"last_error":j.get("last_error")}
                        for j in new_history.get("jobs",[]) if j.get("state")!="scheduled"]}})
    ingest_on = o["flags"].get("SPORTS_INGEST")
    sched = o.get("scheduler") or {}
    jobs = sched.get("jobs") or {}
    daily_state = o.get("grades_daily") or {}
    if (jobs.get("grades-daily") or {}).get("enabled"):
        if daily_state.get("last_error"):
            out.append({"level": "page", "code": "daily_grading_incomplete", "detail": daily_state["last_error"]})
        if daily_state.get("publish_pending"):
            out.append({"level": "warn", "code": "daily_report_unpublished", "detail": {
                "attempt_day": daily_state.get("attempt_day")}})
    out.extend(scorecard_alerts(o, jobs))
    out.extend(forward_alerts(o, jobs))
    out.extend(kalshi_alerts(o, jobs))
    if o.get("scheduler_alive") is False:
        out.append({"level": "page", "code": "scheduler_down", "detail": "the job scheduler thread is not running"})
    # the collector: "ingest" (one job) or one "ingest-<league>" job per league (game-day cadence, scheduler.py)
    for jname in sorted(n for n in jobs if n == "ingest" or (n.startswith("ingest-") and n != "ingest-kalshi")):
        ing = jobs.get(jname) or {}
        if not (ingest_on and ing.get("enabled")):
            continue
        last_ok = ing.get("last_ok_at")
        every = max(ing.get("every_s") or 900, 900)     # a 5-minute pre-tip cadence does not tighten the page
        if last_ok is None and (sched.get("uptime_s") or 0) > 3 * every:
            out.append({"level": "page", "code": "worker_down", "detail": {"job": jname, "last_exit": ing.get("last_exit")}})
        elif last_ok is not None and time.time() - last_ok > 3 * every:
            out.append({"level": "page", "code": "worker_down", "detail": {"job": jname, "last_ok_age_s":
                                                                           round(time.time() - last_ok)}})
    feeds = o.get("feeds") or {}
    if ingest_on:
        if feeds.get("error") or feeds.get("store") == "not_created":
            out.append({"level": "warn", "code": "feed_status_unavailable",
                        "detail": {"error": feeds.get("error") or feeds.get("store")}})
        for plat, f in (feeds.get("platforms") or {}).items():
            lim = ALERT_RULES["kalshi_stale_min"] if plat.startswith("kalshi") else ALERT_RULES["feed_stale_min"]
            if f.get("age_min") is None or f["age_min"] > lim:
                out.append({"level": "warn", "code": "feed_stale", "detail": {"platform": plat, **f, "limit_min": lim}})
    if feeds.get("storage_incomplete"):
        out.append({"level": "warn", "code": "storage_scan_incomplete",
                    "detail": {"reason": "Data directory usage and rewrite reserve unavailable"}})
    else:
        # the same measure the worker pauses on: the whole data directory against store_cap_mb (2026-11-05: the alert read
        # canonical.db alone, so ingestion paused for ~14 h with no store_full alert)
        mb = sum(v for v in (feeds.get("data_mb") or {}).values() if isinstance(v, (int, float))) or feeds.get("store_mb")
        try:
            from .worker import store_cap_mb
            lf = feeds.get("largest_file") or {}
            stop_mb = store_cap_mb(float(os.environ.get("SPORTS_STORE_MAX_MB", "1500")), None,   # read now, as before
                                   lf.get("mb"))[0]   # positional: tests stub it with *a
        except Exception:                                   # noqa: BLE001 - the alert never breaks ops
            stop_mb = float(os.environ.get("SPORTS_STORE_MAX_MB", "1500"))
        warn_mb = 0.8 * stop_mb
        if ALERT_RULES["store_warn_mb"] is not None:
            warn_mb = min(ALERT_RULES["store_warn_mb"], warn_mb)
        if mb is not None and mb >= stop_mb:
            out.append({"level": "page", "code": "store_full_ingest_paused", "detail": {"store_mb": mb, "max_mb": stop_mb}})
        elif mb is not None and mb >= warn_mb:
            out.append({"level": "warn", "code": "store_large", "detail": {"store_mb": mb, "max_mb": stop_mb}})
    disk = feeds.get("disk") or {}
    if disk.get("used_pct") is not None and disk["used_pct"] >= 90:
        out.append({"level": "page", "code": "disk_90", "detail": disk})
    elif disk.get("used_pct") is not None and disk["used_pct"] >= 80:
        out.append({"level": "warn", "code": "disk_80", "detail": disk})
    if o.get("rss_mb") and o["rss_mb"] > ALERT_RULES["rss_warn_frac"] * o["rss_max_mb"]:
        out.append({"level": "warn", "code": "service_memory_high", "detail": {"rss_mb": o["rss_mb"]}})
    svc = o["service"]
    if svc["requests"] and (svc["rejected_busy"] + svc["errors_5xx"]) / svc["requests"] > 0.01:
        out.append({"level": "warn", "code": "service_shedding", "detail": {k: svc[k] for k in
                                                                         ("requests", "rejected_busy", "errors_5xx")}})
    pool = o["db_pool"]
    # Keep lifetime counters for diagnosis, but a recovered incident must stop paging the dashboard.
    recent_error = (pool.get("last_error_at") is not None and time.time() - pool["last_error_at"] <= 300)
    legacy_error = "last_error_at" not in pool and (pool.get("waits_timed_out") or pool.get("queries_interrupted"))
    if recent_error or legacy_error:
        out.append({"level": "warn", "code": "store_slow", "detail": o["db_pool"]})
    # jobs-1223: the slips pool is built only while a page asks for it. With nothing asked for, and the research pages
    # made elsewhere, a late prebuilt run harms nobody (a failing one is still reported)
    pre = o.get("prebuilt") or {}
    resting = {"prebuilt"} if pre.get("idle") and not pre.get("snapshots") and not any(
        x.get("research") for x in pre["idle"].values()) else set()
    uptime = sched.get("uptime_s")
    for name, j in jobs.items():
        if not j.get("enabled"):
            continue
        # These stages used to stay quiet during the long retry backoff: unlike
        # collectors they had no success-age check. A healthy HTTP server alone
        # does not mean new forecasts or settlements are being produced.
        # sg-stability: the soccer / tennis learning jobs publish those sports' grades (forecasts.json) - same rule
        # Every enabled periodic stage matters: source capture, imports, snapshots,
        # settlement, results and archives. A name whitelist silently missed new
        # sports and maintenance jobs. On-demand jobs have no cadence and are skipped.
        collector_has_own_alert = name == "ingest" or (name.startswith("ingest-") and name != "ingest-kalshi")
        if j.get("every_s") and not collector_has_own_alert and name not in resting:
            every = j.get("every_s")
            if every:
                limit = _job_limit(name, max(3 * every, every + (j.get("timeout_s") or 0), 1800))
                last_ok = j.get("last_ok_at")
                age = time.time() - last_ok if last_ok is not None else (sched.get("uptime_s") or 0)
                # turns-1223: a last success from before this start is known now. It counts, but the job first gets its turn
                fresh = (uptime is not None and age > uptime and not j.get("starts")
                         and uptime < min(max(every, 300.0), BOOT_GRACE_S))
                if age > limit and not fresh:
                    out.append({"level": "page", "code": "grading_job_stale", "detail": {
                        "job": name, "success_age_s": round(age), "limit_s": limit,
                        "last_exit": j.get("last_exit"), "next_start": j.get("next_start")}})
        if j.get("failures_in_a_row", 0) >= 3:
            out.append({"level": "warn", "code": "job_failing", "detail": {"job": name, "last_exit": j.get("last_exit")}})
        code = str((j.get("last_exit") or {}).get("code"))
        if code.startswith("killed_over_cap") and j.get("failures_in_a_row", 0) >= 2:
            out.append({"level": "page", "code": "job_over_cap", "detail": {"job": name, "cap_mb": j.get("cap_mb"),
                                                                           "last_exit": j.get("last_exit")}})
        qs = j.get("queued_since")
        if qs and not j.get("starts") and j.get("starve_carry"):
            qs = min(qs, j["starve_carry"])             # turns-1223: a wait that began before the restart
        if qs and name not in resting and time.time() - qs > _job_limit(name, max(1800, 2 * (j.get("every_s") or 0))):
            out.append({"level": "warn", "code": "job_starved", "detail": {"job": name, "waiting_s": round(time.time() - qs)}})
    if o["flags"].get("SPORTS_API"):
        for name, sn in ((o.get("prebuilt") or {}).get("snapshots") or {}).items():
            if sn.get("age_s") is None or sn["age_s"] > 3 * sn["max_age_s"]:
                out.append({"level": "warn", "code": "snapshot_stale", "detail": {"snapshot": name, **sn}})
    # drain-1119: soccer / tennis history stores against their budget (backfill pauses at 100 %, every write stops at
    # 150 % - live results included); quotes.db stops the board at its own 250 MB cap
    for sport, st in (o.get("expansion_storage") or {}).items():
        if not isinstance(st, dict) or not st.get("enabled") or st.get("canonical_mb") is None:
            continue
        detail = {"sport": sport, "canonical_mb": st["canonical_mb"], "budget_mb": st.get("budget_mb"),
                  "state": st.get("state")}
        if st.get("state") == "full":
            out.append({"level": "page", "code": "expansion_store_full", "detail": detail})
        elif st.get("state") in ("backfill_paused", "warn"):
            out.append({"level": "warn", "code": "expansion_store_large", "detail": detail})
        out.extend(expansion_side_alerts(sport, st))
    for sport, row in (o.get("expansion_learning") or {}).items():
        if not isinstance(row, dict) or not row.get("enabled"):
            continue
        rep = row.get("report") or {}
        if (rep.get("forecasts") or {}).get("reason") == "storage_full":
            out.append({"level": "warn", "code": "expansion_capture_storage_full",
                        "detail": {"sport": sport, "at": rep.get("at"),
                                   "saved": (rep.get("forecasts") or {}).get("saved", 0)}})
        # A rejected write can precede successful maintenance in this same cycle.
        published = rep.get("published_model")
        pending = published.get("pending") if isinstance(published, dict) else None
        missed = pending.get("storage_full") if isinstance(pending, dict) else None
        if type(missed) is int and missed > 0:
            out.append({"level": "page", "code": "expansion_forecast_storage_full",
                        "detail": {"sport": sport, "at": rep.get("at"), "unsaved": missed}})
        blocked = _expansion_maintenance_blocked(rep.get("upkeep"))
        if blocked:
            out.append({"level": "warn", "code": "expansion_maintenance_blocked",
                        "detail": {"sport": sport, "at": rep.get("at"), "steps": blocked}})
        errs = {k: (rep.get(k) or {}).get("error") for k in ("published_model", "published_reviews", "reviews", "forecasts")
                if isinstance(rep.get(k), dict) and (rep.get(k) or {}).get("error")}
        for k, v in ((rep.get("upkeep") or {}).items() if isinstance(rep.get("upkeep"), dict) else ()):
            if isinstance(v, dict) and v.get("error"):
                errs["upkeep_" + k] = v["error"]
        if errs:
            out.append({"level": "warn", "code": "expansion_learning_step_error", "detail": {"sport": sport, **errs}})
        age = row.get("forecasts_age_s")
        if os.environ.get("SPORTS_FORECAST") == "1" and (age is None or age > EXPANSION_FORECASTS_STALE_S):
            out.append({"level": "page", "code": "expansion_forecasts_stale", "detail": {
                "sport": sport, "age_s": age, "limit_s": EXPANSION_FORECASTS_STALE_S}})
    # ppsoccer-1119: PrizePicks soccer tab 82 not read OK for 15 min, a league tab whose latest read failed with no good
    # read for 15 min, or a soccer tab with lines that is not in the exact league table (it is never read until a person adds it)
    pps = o.get("expansion_pp_soccer")
    # kill switch on (SCOUT_SOCCER_PP_LEAGUES=0): the status file is frozen on purpose - no tab alerts
    if isinstance(pps, dict) and pps.get("leagues") and not pps.get("kill_switch_off"):
        for lg in pps["leagues"]:
            # Tab 82: no good read for 15 min. A league tab is read in rotation (adaptive coverage), so a tab simply not
            # read lately is normal: it alerts only when its LATEST read failed and its last good one is 15 min old.
            failing = (lg.get("last_error_at") or "") > (lg.get("last_ok_at") or "")
            if lg.get("id") == 82 or (lg.get("fetched") and failing):
                age = None
                try:
                    from .contracts import parse_utc
                    age = time.time() - parse_utc(lg["last_ok_at"]).timestamp() if lg.get("last_ok_at") else None
                except (TypeError, ValueError):
                    pass
                if age is None or age > 900:
                    out.append({"level": "warn", "code": "pp_soccer_tab_stale", "detail": {
                        "id": lg.get("id"), "name": lg.get("name"), "last_ok_at": lg.get("last_ok_at"),
                        "last_error": lg.get("last_error")}})
        for lg in pps.get("unmapped_with_lines") or []:
            out.append({"level": "warn", "code": "pp_soccer_tab_unmapped", "detail": lg})
        for lg in pps.get("renamed") or []:
            out.append({"level": "warn", "code": "pp_soccer_tab_renamed", "detail": lg})
        # soccer-collapse-1201: the member lines of one source (or the whole PrizePicks soccer board) fell by half or more in one
        # run within the last 15 min, with the quotes job's own cause class (rate_limited / read_failed / partial_response /
        # not_reread / unmapped / state_lost / withdrawn / started)
        for ev in ((pps.get("collapse") or {}).get("events") or [])[-10:]:
            if not isinstance(ev, dict) or _age_s(ev.get("at")) is None or not 0 <= _age_s(ev.get("at")) <= 900:
                continue
            out.append({"level": "warn", "code": "pp_soccer_board_drop", "detail": {
                k: ev.get(k) for k in ("at", "source", "name", "before", "after", "cause", "lost")}})
    if not o.get("token_configured"):
        out.append({"level": "page", "code": "token_secret_missing", "detail": "SPORTS_TOKEN_SECRET unset or short"})
    return out


DAILY_HELD_PAGE_S = 86400               # grades-daily held this long (one game day) pages (settlepost-1120 review)


def _age_s(iso):
    try:
        return round(time.time() - datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
    except (TypeError, ValueError):
        return None


FORWARD_STALE_RUNS = 3     # fo-1: a league with no finished forecast in 3 forward cadences (90 min) -> warn


def forward_alerts(o, jobs, now=None):
    """fo-1 (audit 2026-11-28): forward forecast failures were silent - a league starved by the 900 s kill or a failed
    history refresh left no trace beside the job's exit code. Admin ops only; never changes a grade."""
    out = []
    mf = jobs.get("model-forward") or {}
    if not mf.get("enabled"):
        return out
    st = o.get("forward_leagues")
    if not isinstance(st, dict):
        return out
    now = time.time() if now is None else now
    lim = FORWARD_STALE_RUNS * float(mf.get("every_s") or 1800)
    from .contracts import parse_utc
    for lg in sorted(k for k in st if not str(k).startswith("_")):      # "_run" = the last run's order
        s = st.get(lg) or {}
        try:
            age = now - parse_utc(s["ok_at"]).timestamp() if s.get("ok_at") else None
        except Exception:                               # noqa: BLE001 - a bad stamp never breaks ops
            age = None
        if age is None or age > lim:
            out.append({"level": "warn", "code": "forward_league_stale",
                        "detail": {"league": lg, "ok_at": s.get("ok_at"), "attempted_at": s.get("attempted_at"),
                                   "error": s.get("error"), "limit_s": lim}})
        wrong = s.get("slate_mismatch")                 # forward-1223: a full read did not find the kept offers (fwd.py)
        try:
            recent = isinstance(wrong, dict) and now - parse_utc(wrong["at"]).timestamp() < 86400
        except Exception:                               # noqa: BLE001 - a bad stamp never breaks ops
            recent = True
        if recent:
            out.append({"level": "warn", "code": "forward_slate_mismatch",
                        "detail": {"league": lg, **wrong, "switch_off": "SPORTS_FORWARD_SLATE_KEEP=0"}})
        if s.get("refresh") in ("failed", "partial"):    # partial = sk-1 kept the season (a source file missing)
            out.append({"level": "warn", "code": "forward_history_refresh_failed",
                        "detail": {"league": lg, "state": s.get("refresh"), "attempted_at": s.get("attempted_at")}})
    return out


KALSHI_PROPS_STALE_S = 7200.0     # sched-boot-1220: a league's Kalshi prop series with no successful read in 2 h -> warn


def kalshi_alerts(o, jobs, now=None):
    """sched-boot-1220 (SVC-3 / D8): the Kalshi NBA / NFL prop sweep per league. The feed-level kalshi age (feed_stale,
    150 min) follows the newest Kalshi write of ANY league, and the job alerts need 2-3 h of one process
    (job_starved / grading_job_stale) - hourly deploys reset them. Live 2026-12-20 06:30Z: NBA prop series last read
    02:29Z (4 h) while the feed age said 93 min and nothing alerted. This reads the persisted sweep progress
    (kalshi_pacing.props.sports.<league>.last_series_ok, written by the worker) and warns when a league's newest successful
    series read is older than SPORTS_ALERT_KALSHI_PROPS_STALE_S (7,200 s; 0 = off). Admin ops only; no new read."""
    out, feed = [], o.get("kalshi_feed")
    if isinstance(feed, dict) and feed.get("on") and feed.get("key"):       # kalshi-live-1230: the live stream has its key and is not running
        down = (time.time() if now is None else now) - (feed.get("since") or 0)
        if feed.get("state") in ("key refused", "stopped", "unreadable") or (feed.get("state") == "waiting" and down > 900):
            out.append({"level": "warn", "code": "kalshi_stream_down", "detail": {"state": feed["state"], "error": feed.get("error")}})
    try:
        lim = float(os.environ.get("SPORTS_ALERT_KALSHI_PROPS_STALE_S", KALSHI_PROPS_STALE_S))
    except ValueError:
        lim = KALSHI_PROPS_STALE_S
    job = jobs.get("ingest-kalshi") or {}
    pacing = o.get("kalshi_pacing")
    if not lim or not job.get("enabled") or not isinstance(pacing, dict):
        return out
    sports = (pacing.get("props") or {}).get("sports") if isinstance(pacing.get("props"), dict) else None
    if not isinstance(sports, dict):
        return out
    now = time.time() if now is None else now
    for lg in sorted(sports)[:8]:
        row = sports.get(lg)
        if not isinstance(row, dict) or not row.get("series"):
            continue
        ok = row.get("last_series_ok")
        ok = float(ok) if type(ok) in (int, float) and math.isfinite(ok) else None
        age = None if ok is None else now - ok
        if age is None or age > lim:
            tried = row.get("attempted")
            price = row.get("last_player_price")
            price_age = round(now - price) if type(price) in (int, float) and math.isfinite(price) and 0 < price <= now else None
            out.append({"level": "warn", "code": "kalshi_props_stale", "detail": {
                "last_partial_price_age_s": price_age,
                "league": lg, "last_series_ok_age_s": None if age is None else round(age),
                "attempted_age_s": round(now - tried) if type(tried) in (int, float) and math.isfinite(tried) else None,
                "latest_ok": row.get("latest_ok"), "series": row.get("series"), "limit_s": lim,
                "state": (pacing.get("props") or {}).get("state"), "hold_s": pacing.get("hold_s"),
                "job_starts": job.get("starts"), "job_queued_since": job.get("queued_since")}})
    return out


def scorecard_alerts(o, jobs):
    """settlepost-1120 review: the model scorecard behind (model/learning_state.json, written by settle-post) and
    grades-daily held because of it - both page. Same limit as the daily hold (SPORTS_DAILY_SCORECARD_MAX_AGE_S, 3 h;
    0 = off); no state file (older settle-post code, fresh data dir) = no alert, as the hold."""
    out = []
    try:
        from .model.daily import scorecard_max_age_s
        lim = scorecard_max_age_s()
    except Exception:                                   # noqa: BLE001 - the alert never breaks ops
        lim = 3 * 3600.0
    ls = o.get("learning_state")
    if lim and isinstance(ls, dict) and (jobs.get("settle-post") or {}).get("enabled"):
        c_age = _age_s(ls.get("complete_at"))
        p_age = _age_s(ls.get("partial_since") or ls.get("at")) if ls.get("partial") else None
        why = []
        if p_age is not None and p_age > lim:
            why.append(f"settle-post passes stopped part way for {p_age} s ({ls.get('events_left')} events left in "
                       f"the sweep)")
        if c_age is not None and c_age > lim:
            why.append(f"last complete scorecard pass {c_age} s ago")
        if why:
            out.append({"level": "page", "code": "scorecard_behind", "detail": {
                "reason": "; ".join(why) + f" (limit {int(lim)} s): grades-daily holds its fit", "limit_s": int(lim),
                "partial": bool(ls.get("partial")), "events_left": ls.get("events_left"),
                "partial_since": ls.get("partial_since"), "partial_age_s": p_age,
                "complete_at": ls.get("complete_at"), "complete_age_s": c_age, "last_run_at": ls.get("at"),
                "last_run_age_s": _age_s(ls.get("at"))}})
    ds = o.get("grades_daily") or {}
    if (jobs.get("grades-daily") or {}).get("enabled") and ds.get("held_since"):
        h_age = _age_s(ds["held_since"])
        if h_age is not None and h_age > DAILY_HELD_PAGE_S:
            out.append({"level": "page", "code": "daily_grading_held", "detail": {
                "reason": ds.get("held_reason") or ((ds.get("last_skip") or {}).get("why")),
                "held_since": ds["held_since"], "held_age_s": h_age, "limit_s": DAILY_HELD_PAGE_S,
                "last_day": ds.get("last_day"), "last_skip": ds.get("last_skip")}})
    return out


EXPANSION_FORECASTS_STALE_S = 1800      # soccer / tennis grades (forecasts.json) older than this page (learning: 180 s)


def _expansion_run_alerts(sport, run):
    """Keep price failures visible without reporting a failed player-history read.

    collect() appends every phase error to the worker's flat errors list.
    Subtract only the occurrences accounted for by optional exchange pricing.
    """
    from .expansion_exchanges import KALSHI_SERIES

    def labels(value):
        return value if isinstance(value, list) else ([value] if value else [])

    def obj(value):
        return value if isinstance(value, dict) else {}

    exchange = obj(obj(run.get("sources")).get("exchanges"))
    prices = labels(exchange.get("errors"))
    errors = list(labels(run.get("errors")))
    for error in prices:
        if error in errors:
            errors.remove(error)
    errors.extend(labels(run.get("error")))
    out = []
    common = {"sport": sport, "at": run.get("finished_at")}
    if errors:
        # Some older error labels include a source path. Never publish it.
        known = {"HttpError", "PageError", "TypeError", "KeyError", "ValueError", "OSError", "OperationalError",
                 "AttributeError", "IndexError", "status_too_large", "invalid_status", "unreadable_status"}
        safe = [e.split(":", 1)[0] if isinstance(e, str) else "" for e in errors[:12]]
        out.append({"level": "warn", "code": "expansion_history_partial", "detail": {
            **common, "records": run.get("records"), "errors": [e if e in known else "history_error" for e in safe]}})
    if prices:
        failures = []
        for item in labels(obj(exchange.get("detail")).get("failures"))[:12]:
            venue = obj(item).get("venue")
            if venue not in ("kalshi", "poly-tag", "poly-series"):
                continue
            row = {"venue": "kalshi" if venue == "kalshi" else "polymarket"}
            series, status = item.get("series"), item.get("status")
            if venue == "kalshi" and isinstance(series, str) and series in KALSHI_SERIES.get(sport, {}):
                row["series"] = series
            if type(status) is int and 100 <= status < 600:
                row["status"] = status
            if row not in failures:
                failures.append(row)
        out.append({"level": "warn", "code": "expansion_exchange_prices_partial", "detail": {
            **common, "error_count": len(prices), "failures": failures}})
    return out


def _expansion_maintenance_blocked(upkeep):
    """Surface failed maintenance separately from size. Normal budget yields resume next cycle."""
    if not isinstance(upkeep, dict):
        return {}
    blocked = {}
    learning, repack = upkeep.get("learning"), upkeep.get("repack")
    reclaim = learning.get("reclaim") if isinstance(learning, dict) else None
    if isinstance(reclaim, dict):
        if reclaim.get("state") == "disk_floor":
            blocked["learning_reclaim"] = "disk_floor"
        elif reclaim.get("error") and reclaim["error"] not in ("interrupted", "database is locked", "database is busy"):
            blocked["learning_reclaim"] = "error"
    if isinstance(repack, dict):
        for name in ("learning", "forecasts"):
            step = repack.get(name)
            if isinstance(step, dict) and step.get("state") in ("disk_floor", "disk_unknown", "has_trigger", "unexpected_columns"):
                blocked[name + "_repack"] = step["state"]
    return blocked


def _expansion_near(store, limit):
    """The original 70% watch point applies to cleanup and the separate write stop."""
    live, cap = store.get("live_mb"), store.get(limit)
    if type(live) in (int, float) and 0 <= live < math.inf and type(cap) in (int, float) and 0 < cap <= 1e10:
        return live >= 0.7 * cap
    return None


def expansion_side_alerts(sport, st):
    """sg-stability 2026-11-20: soccer / tennis side stores and archives - before anything fills or goes dark."""
    run = st.get('history_run') or {}
    out = _expansion_run_alerts(sport, run)
    q = st.get("quotes_history") or {}
    cap = q.get("cap_mb") or st.get("quotes_cap_mb", 250)
    live = q.get("live_mb") if q.get("live_mb") is not None else st.get("quotes_mb")
    if q.get("state") == "paused_at_cap":
        out.append({"level": "page", "code": "expansion_quotes_full", "detail": {"sport": sport, "live_mb": live,
                                                                               "cap_mb": cap}})
    elif live is not None and (live >= 0.8 * cap or (q.get("days_to_cap") is not None and q["days_to_cap"] < 3)):
        out.append({"level": "warn", "code": "expansion_quotes_large", "detail": {
            "sport": sport, "quotes_mb": live, "cap_mb": cap, "days_to_cap": q.get("days_to_cap"),
            "mb_per_day": q.get("mb_per_day")}})
    if q.get("state") == "error" or (q.get("archive") or {}).get("error"):
        out.append({"level": "warn", "code": "expansion_quotes_history_error", "detail": {
            "sport": sport, "error": q.get("error") or (q.get("archive") or {}).get("error")}})
    for name, s in ((st.get("side_stores") or {}).items() if isinstance(st.get("side_stores"), dict) else ()):
        if not isinstance(s, dict):
            continue
        # cap_mb is an archive target. Older reports lack a separate write stop.
        near = _expansion_near(s, "hard_mb")
        if s.get("full"):
            out.append({"level": "page", "code": "expansion_store_cap", "detail": {"sport": sport, "store": name, **s}})
        elif near or (near is None and _expansion_near(s, "cap_mb")):
            out.append({"level": "warn", "code": "expansion_store_cap_near", "detail": {"sport": sport, "store": name, **s}})
    v = st.get("archive_verify") or {}
    if v.get("n_bad"):
        out.append({"level": "page", "code": "expansion_archive_bad", "detail": {"sport": sport, "bad": v.get("bad")}})
    try:
        from .contracts import parse_utc
        oldest = v.get("oldest_at")
        if oldest and time.time() - parse_utc(oldest).timestamp() > 48 * 3600:
            out.append({"level": "warn", "code": "expansion_archive_verify_stale", "detail": {
                "sport": sport, "oldest_at": oldest}})
    except (TypeError, ValueError):
        pass
    return out


_SCHED = {"obj": None, "thread": None, "started": None}


def scheduler_state():
    from . import scheduler
    st = scheduler.state()
    st["uptime_s"] = round(time.time() - _SCHED["started"]) if _SCHED["started"] else None
    return st


def prebuilt_state():
    try:
        from . import prebuilt
        return prebuilt.state()
    except Exception as e:                              # noqa: BLE001
        return {"error": type(e).__name__}


def board_builds():
    """league -> the last finished board build: seconds, per-stage seconds, counts (admin ops only)."""
    from . import snapshots
    out = {}
    now = time.time()
    for lg in os.environ.get("SPORTS_LEAGUES", "nba nfl").split():
        try:
            m = json.loads((snapshots.snap_root() / lg / "manifest.json").read_text(encoding="utf-8"))
            out[lg] = {k: m.get(k) for k in ("built_at", "build_s", "build_stage_s", "counts")}
            out[lg]["freshness"] = league_freshness(lg, m, now)
        except (OSError, ValueError):
            out[lg] = None
    return out


def _age_at_s(iso_s, now):
    try:
        return round(now - datetime.fromisoformat(str(iso_s).replace("Z", "+00:00")).timestamp(), 1) if iso_s else None
    except ValueError:
        return None


def league_freshness(lg, manifest, now=None):
    """audit-refresh-1210 (admin ops only, additive): the three ages of one league's board, kept apart - the audit saw
    a board snapshot 8-11 min old carrying PrizePicks / Underdog lines last read 38 min before.
      snapshot: the board build's own data time (manifest as_of, taken when the build began) and its finish (built_at);
      source:   per market source, the newest stored re-read of any of its offers AS RECORDED BY THAT BUILD
                (manifest sources.*.last_read_at) - what the snapshot actually carries;
      collector: the league's pick'em / ESPN collector job (ingest-<lg>) in THIS process - last start / last good exit;
                None after a restart until its first run (never read as fresh).
    Page age (the hub's served copy) is the esports admin coverage page's own row."""
    now = time.time() if now is None else now
    src = {}
    for name, s in sorted(((manifest or {}).get("sources") or {}).items()):
        if isinstance(s, dict) and (s.get("last_read_at") or s.get("offers")):
            src[name] = {"last_read_at": s.get("last_read_at"), "age_s": _age_at_s(s.get("last_read_at"), now),
                         "offers": s.get("offers")}
    as_of = (manifest or {}).get("as_of")
    col = None
    try:
        from . import scheduler
        j = scheduler.JOBS.get(f"ingest-{lg}")
        if j:
            ok, last = j.get("last_ok_at"), j.get("last_start")
            col = {"job": f"ingest-{lg}", "last_start_age_s": round(now - last, 1) if last else None,
                   "last_ok_age_s": round(now - ok, 1) if ok else None, "running": bool(j.get("pid")),
                   "queued_s": round(now - j["queued_since"], 1) if j.get("queued_since") else None}
    except Exception:                                   # noqa: BLE001 - ops never fails on it
        col = None
    return {"snapshot": {"as_of": as_of, "age_s": _age_at_s(as_of, now), "built_at": (manifest or {}).get("built_at"),
                         "built_age_s": _age_at_s((manifest or {}).get("built_at"), now)},
            "source": src, "collector": col}


def settle_stages(name="settle_stages.json"):
    """The last finished settle run: seconds since its start at the end of each stage (admin ops only).
    settle_post_stages.json: the settle-post job (scorecards + their counters); results_ledger_stages.json: the
    results-ledger job (2026-11-20, formerly inside settle-post) - each written after each stage."""
    from . import config
    try:
        return json.loads((config.DATA_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sheets_stages():
    """The sheets job's steps: this run (finished false after a kill names the step) and the last finished run."""
    from . import config
    try:
        return json.loads((config.DATA_DIR / "sheets_stages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def expansion_learning_status():
    """Small worker-written reports only. Never starts fitting or reads a DB."""
    from pathlib import Path
    from . import config
    root = Path(os.environ.get('SCOUT_EXPANSION_DATA_DIR') or config.DATA_DIR / 'expansion')
    out = {}
    for sport in ('soccer','tennis'):
        enabled = os.environ.get(f'SCOUT_{sport.upper()}_ENABLED') == '1'
        row = {'enabled':enabled,'report':None}
        if enabled:
            try:
                path = root / sport / 'learning-status.json'
                if path.stat().st_size <= 65536:
                    row['report'] = json.loads(path.read_text(encoding='utf-8'))
            except (OSError,ValueError):
                pass
            try:                                        # sg-stability: how old the published grades are
                row['forecasts_age_s'] = round(time.time() - (root / sport / 'forecasts.json').stat().st_mtime)
            except OSError:
                row['forecasts_age_s'] = None
        out[sport] = row
    return out


_EXP_STORE = {"t": 0.0, "v": None}


def expansion_storage():
    """Soccer / tennis store sizes against the history budget (stat() + worker JSON only; cached 60 s)."""
    if _EXP_STORE["v"] is not None and time.time() - _EXP_STORE["t"] < 60:
        return _EXP_STORE["v"]
    out = {}
    try:
        from .expansion_history import storage_status
        for sport in ("soccer", "tennis"):
            try:
                out[sport] = storage_status(sport)
                # Keep the original cleanup signal in the admin report even with ample write room.
                stores = out[sport].get("side_stores")
                if isinstance(stores, dict):
                    for store in stores.values():
                        if isinstance(store, dict):
                            store["archive_target_near"] = _expansion_near(store, "cap_mb")
            except Exception as e:                      # noqa: BLE001 - ops never breaks on it
                out[sport] = {"error": type(e).__name__}
    except Exception as e:                              # noqa: BLE001
        out = {"error": type(e).__name__}
    _EXP_STORE.update(t=time.time(), v=out)
    return out


def expansion_pp_soccer():
    """PrizePicks soccer per-tab counts (2026-11-19): the soccer quotes job's own small status file; no request, no DB."""
    try:
        from .expansion_board import pp_soccer_status
        return pp_soccer_status()
    except Exception as e:                              # noqa: BLE001 - ops never breaks on it
        return {"error": type(e).__name__}


def ops():
    from . import kalshi_pace
    with _SLOCK:
        s = dict(STATS)
        recent_failures = list(_RECENT_5XX)
    s["avg_ms"] = round(s.pop("ms_total") / max(1, s["requests"]), 1)
    s["uptime_s"] = round(time.time() - s.pop("started"))
    return {"version": VERSION, "service": s, "recent_failures": recent_failures,
            "threads_max": THREADS, "rss_mb": round(rss_mb() or 0, 1),
            "rss_max_mb": MAX_MB, "draining": _STATE["draining"], "threads": threading.active_count(),
            "rss_watch": dict(WATCH, over_samples=OVER_SAMPLES, hard_mb=round(HARD_FRAC * MAX_MB, 1)),   # svc-1220
            "db_pool": web.pool_stats(), "cache": web.cache_stats(), "flags": flags.state(), "scheduler": scheduler_state(),
            "offer_controls": offer_controls(),
            "scheduler_alive": bool(_SCHED["thread"] and _SCHED["thread"].is_alive()) if _SCHED["thread"] else None,
            "prebuilt": prebuilt_state(),
            "board_builds": board_builds(),
            "period_research": settle_stages("new_sports/period-research.json"),
            "ingest_sources": settle_stages("ingest_sources.json"),     # feeds-1223: each league's last pass, source by source
            "settle_stages": settle_stages(), "settle_post_stages": settle_stages("settle_post_stages.json"),
            "results_ledger_stages": settle_stages("results_ledger_stages.json"),
            "sheets_stages": sheets_stages(),
            # results-public job (rc-1): its steps + results_cache {partial, chunks_done, chunks_total, ...}
            "results_stages": settle_stages("results_stages.json"),
            "grades_daily": settle_stages("model/daily_state.json"),
            "forward_leagues": settle_stages("model/api/forward_leagues.json"),     # fo-1: per-league forward stamps
            "learning_state": settle_stages("model/learning_state.json"),
            "expansion_learning": expansion_learning_status(), "expansion_storage": expansion_storage(),
            "expansion_pp_soccer": expansion_pp_soccer(), "kalshi_pacing": kalshi_pace.status(), "kalshi_feed": __import__("sports.kalshi_feed", fromlist=["x"]).status(),
            "token_configured": authtoken.configured(), "feeds": feed_state(),
            "encoding": dict(ENC_STATS, cached_bodies=len(_ENC)),
            "restarts": service_life.recent(10), "rss_high": service_life.high_recent(5), "cgroup": service_life.cgroup()}


def ops_with_alerts():
    o = ops()
    from .config import DATA_DIR
    from .new_sports.capture_health import status as capture_status, alerts as capture_alerts
    from .new_sports.capture_health import receipt_alerts, shadow_status
    o["new_sports_shadow"] = shadow_status(DATA_DIR / "new_sports")
    from .new_sports import nhl_member_status
    recent_nhl = nhl_member_status.recent(DATA_DIR / "new_sports")
    if recent_nhl:
        o["nhl_member_builds"] = recent_nhl
    try:
        from .new_sports.side_record import status as side_counts
        o["model_side_record"] = side_counts(DATA_DIR / "new_sports")
    except Exception:
        o["model_side_record"] = {}
    try:                                                # valcod-1220: Valorant / CoD NS-REL-3 evaluation summary (file read)
        from .new_sports.valcod_release import read as valcod_release
        o["valcod_release"] = valcod_release(DATA_DIR / "new_sports")
    except Exception:
        o["valcod_release"] = {}
    try:
        from .new_sports.physical_release import read as physical_status
        o["physical_release"] = physical_status(DATA_DIR / "new_sports")
    except Exception:
        o["physical_release"] = {}
    o["new_sports_capture"] = capture_status(DATA_DIR / "new_sports")
    try:                                                # pp-left-out-1223: every league in PrizePicks' last list, by name
        from .pp_slate import listed_now
        o["prizepicks_listed"] = listed_now()
    except Exception:
        o["prizepicks_listed"] = {}
    try:
        from . import ud_slate
        o["underdog_listed"] = ud_slate.listed_now(DATA_DIR / "new_sports" / ud_slate.FILE)
        listing_alerts = ud_slate.listing_alerts(o["underdog_listed"])
    except Exception:
        o["underdog_listed"] = {"state": "unknown"}
        listing_alerts = []
    if os.environ.get("SCOUT_NEW_SPORTS_IMPORT", "0") == "1":
        o["new_sports_import"] = settle_stages("new_sports_handoff/last-drain.json")
    if os.environ.get("SCOUT_NEW_SPORTS_HISTORY", "0") == "1":
        from .config import DATA_DIR
        from .new_sports.automatic import status as new_sports_status
        o["new_sports_history"] = new_sports_status(DATA_DIR / "new_sports", recent_only=True)
    o["alerts"] = alerts(o) + capture_alerts(o["new_sports_capture"], (o.get("service") or {}).get("uptime_s", 0))
    o["alerts"].extend(receipt_alerts(o["new_sports_shadow"]))
    o["alerts"].extend(listing_alerts)
    try:
        from . import listed_coverage
        o["major_inventory_expected"] = listed_coverage.expected()
        checks = listed_coverage.status(DATA_DIR / "new_sports",
                {"prizepicks":o["prizepicks_listed"], "underdog":o["underdog_listed"]})
        o["major_inventory"] = checks
        o["alerts"].extend(listed_coverage.alerts(checks))
    except Exception:
        o["major_inventory"] = []
    runway = storage_runway_state(o)
    if runway is not None:
        from forecast_feedback import storage_runway
        o["storage_runway"] = runway
        o["alerts"].extend(storage_runway.alerts(runway["stores"]))
    return o


def storage_runway_state(o):
    """speed-storage-1217: days until each store stops recording, from sizes this snapshot already holds plus one small hourly
    sample file. None when SCOUT_STORAGE_RUNWAY=0 or on any failure (ops never breaks on it)."""
    try:
        from forecast_feedback import opportunity, storage_runway as sr
        if not sr.on():
            return None
        from . import expansion_exchanges, storage_room
        from .config import DATA_DIR
        sizes, limits = sr.sports_limits(o, opportunity.CAP, storage_room.pg04_cap(DATA_DIR), expansion_exchanges.DB_MAX_BYTES)
        if not sizes:
            return None
        samples = sr.record(DATA_DIR / sr.FILE, sizes)
        return {"version": sr.VERSION, "stores": sr.check(samples, limits),
                "mb_per_day": {k: sr.mb_per_day(samples, k) for k in sizes}}
    except Exception as e:                              # noqa: BLE001
        print(f"storage runway: {type(e).__name__}", flush=True)
        return None


SWITCHES_PATH = "/api/sports/admin/switches"             # this service's default switches, on / off only (scout_flags)


# ------------------------------------------------------------------------------------ ro-1 summary for ops (fx1204)
# GET /api/sports/admin/ro1_summary: the ro-1 shadow recorder's COUNTS ONLY (rows recorded, last write, size vs the
# SPORTS_RO1_MAX_MB budget, per league), with the SAME auth as /admin/ops (X-Admin-Token == ADMIN_TOKEN, or a token of
# role admin). The recorder module itself is never imported here (its isolation test allows only the forward hook):
# shadow.db is read directly, read-only (mode=ro), with a short lock wait and a progress-handler time budget. Every
# per-league count runs on an index (ro1_inputs_event / ro1_box_seen_game cover league + rowid), the answer is cached
# RO1_SUMMARY_TTL_S with single-flight (700 simultaneous callers = one read), and a failed read is never cached.
# No grade, chance, stake, board or member page reads this. Rollback: SPORTS_OPS_RO1_SUMMARY=0 -> the route is 404.
RO1_SUMMARY_PATH = "/api/sports/admin/ro1_summary"
RO1_SUMMARY_TTL_S = 60
RO1_SUMMARY_BUDGET_S = 4.0
_OFF_WORDS = ("0", "false", "no", "off")


def ro1_summary_on():
    return os.environ.get("SPORTS_OPS_RO1_SUMMARY", "1").strip().lower() not in _OFF_WORDS


def _ro1_summary_read(path=None):
    from pathlib import Path
    import sqlite3
    from . import config
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    try:
        budget = int(float(os.environ.get("SPORTS_RO1_MAX_MB", "1000")) * 1_000_000)
    except ValueError:
        budget = None
    out = {"schema": "ro1-summary-1", "recorder_switch_on":
           os.environ.get("SPORTS_SHADOW_RO1", research_recorders.default()).strip().lower() not in _OFF_WORDS,
           "read_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "cache_ttl_s": RO1_SUMMARY_TTL_S,
           "budget_bytes": budget, "leagues": {}}
    files = {}
    for suffix in ("", "-wal"):
        try:
            files["shadow.db" + suffix] = (p.parent / (p.name + suffix)).stat().st_size
        except OSError:
            pass
    out["file_bytes"] = files
    if "shadow.db" not in files:
        out["state"] = "no_shadow_db"
        return out
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5, check_same_thread=False)
    deadline = time.monotonic() + RO1_SUMMARY_BUDGET_S
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    try:
        con.execute("PRAGMA busy_timeout = 500")
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ro1%'")}
        if "ro1_inputs" not in names:
            out["state"] = "no_ro1_tables"
            return out
        leagues = out["leagues"]

        def at(table, col, rid):
            r = con.execute(f"SELECT {col} FROM {table} WHERE id = ?", (rid,)).fetchone() if rid else None
            return r[0] if r else None

        for lg, n, ev, lo, hi in con.execute("SELECT league, COUNT(*), COUNT(DISTINCT event_id), MIN(id), MAX(id) "
                                             "FROM ro1_inputs GROUP BY league"):
            leagues[lg] = {"rows": n, "events": ev, "first_recorded_at": at("ro1_inputs", "recorded_at", lo),
                           "last_recorded_at": at("ro1_inputs", "recorded_at", hi),
                           "last_as_of": at("ro1_inputs", "as_of", hi)}
        if "ro1_box_seen" in names:
            for lg, n, hi in con.execute("SELECT league, COUNT(*), MAX(id) FROM ro1_box_seen GROUP BY league"):
                leagues.setdefault(lg, {})["box_ledger_rows"] = n
                leagues[lg]["box_ledger_last_seen_at"] = at("ro1_box_seen", "first_seen_at", hi)
        if "ro1_cursor" in names:
            for lg, as_of, upd in con.execute("SELECT league, as_of, updated_at FROM ro1_cursor LIMIT 16"):
                leagues.setdefault(lg, {})["cursor"] = {"as_of": as_of, "updated_at": upd}
        out["rows_total"] = sum(v.get("rows", 0) for v in leagues.values())
        out["snapshots_total"] = con.execute("SELECT COUNT(*) FROM ro1_snapshots").fetchone()[0] \
            if "ro1_snapshots" in names else None
        meta = {}
        if "ro1_meta" in names:
            for k, v in con.execute("SELECT k, v FROM ro1_meta ORDER BY k LIMIT 64"):
                meta[str(k)[:64]] = int(v) if str(v).lstrip("-").isdigit() else str(v)[:64]
        out["counters"] = meta
        written = meta.get("bytes_written") if isinstance(meta.get("bytes_written"), int) else None
        out["bytes_written_total"] = written
        out["budget_used_share"] = round(written / budget, 4) if written is not None and budget else None
        out["state"] = "ok"
        return out
    finally:
        con.close()


def ro1_summary():
    """(code, body) for the ops route. A failed or interrupted read answers 503 and is not cached (the next call
    re-reads); a held single-flight answers 503 sports_busy."""
    try:
        return 200, web.cached(("ops_ro1_summary",), _ro1_summary_read, ttl=RO1_SUMMARY_TTL_S)
    except web.Busy:
        return 503, {"error": "sports_busy"}
    except Exception as e:                              # noqa: BLE001 - lock / budget / damaged file: say so, no 500
        return 503, {"error": "ro1_summary_unavailable", "why": type(e).__name__}


# ------------------------------------------------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"                       # keep-alive (browsers, the gateway pool)
    one_shot = False                                    # True: the reserved health path (Server.process_request)
    server_version = "scout-sports"
    sys_version = ""

    def log_message(self, fmt, *a):                     # no access log lines (tokens never logged)
        pass

    def _cors(self):
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if not origin:
            return {}, True
        if origin in allowed_origins():
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Max-Age": "600"}, True
        return {}, False

    def _send(self, code, body, ctype="application/json", headers=None):
        if code >= 500:
            failure = _failure_summary(getattr(self, "path", ""), code, body)
            with _SLOCK:
                _RECENT_5XX.append(failure)
                del _RECENT_5XX[:-32]
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, default=str).encode("utf-8")
        if str(ctype).startswith("application/json") and android_member.native(self.headers):
            body = android_member.response(self.path, body)
        headers = dict(headers or {})
        cache = "no-store"
        if self.command == "GET" and code == 200 and len(body) >= 256 and getattr(self, "_member_ok", False):
            # member answers (snapshot-backed, they change every ~45 s): revalidate with ETag -> 304, gzip once per body
            etag = etag_of(body)
            cache = "private, no-cache"
            headers["Vary"] = "Accept-Encoding" + (", Origin" if "Vary" in headers else "")
            if etag_matches(self.headers.get("If-None-Match"), etag):
                with _ENC_LOCK:
                    ENC_STATS["not_modified"] += 1
                headers["ETag"] = etag
                return self._send_raw(304, b"", ctype, headers, cache)
            if len(body) >= GZIP_MIN and accepts_gzip(self.headers.get("Accept-Encoding")):
                body = gzipped(etag, body)
                headers["Content-Encoding"] = "gzip"
                headers["ETag"] = etag[:-1] + '-gz"'
                with _ENC_LOCK:
                    ENC_STATS["gzip_served"] += 1
            else:
                headers["ETag"] = etag
                with _ENC_LOCK:
                    ENC_STATS["identity_served"] += 1
        return self._send_raw(code, body, ctype, headers, cache)

    def _send_raw(self, code, body, ctype, headers, cache):
        with _ENC_LOCK:
            ENC_STATS["bytes_out"] += len(body)
        with _SLOCK:
            STATS["requests"] += 1
            STATS["ms_total"] += (time.time() - self._t0) * 1000
            if code >= 500:
                STATS["errors_5xx"] += 1
        try:
            self.send_response(code)
            if code != 304:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in csp_headers():                  # SCOUT_CSP / SCOUT_HSTS switches: off = nothing added here
                self.send_header(k, v)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if _STATE["draining"]:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD" and code != 304:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True

    def do_OPTIONS(self):
        self._t0 = time.time()
        cors, ok = self._cors()
        if not ok:
            with _SLOCK:
                STATS["forbidden_origin"] += 1
            return self._send(403, {"error": "origin_not_allowed"})
        return self._send(204, b"", "text/plain", cors)

    def do_GET(self):
        _PATHS[threading.get_ident()] = "GET " + self.path.split("?")[0][:120]
        try:
            self._serve("GET")
        finally:
            _PATHS.pop(threading.get_ident(), None)

    def do_POST(self):
        _PATHS[threading.get_ident()] = "POST " + self.path.split("?")[0][:120]
        try:
            self._serve("POST")
        finally:
            _PATHS.pop(threading.get_ident(), None)

    def _serve(self, method):
        self._t0 = time.time()
        self._member_ok = False
        u = urlparse(self.path)
        if self.one_shot:                               # no request slot is held: health only, one answer, then close
            self.close_connection = True
            if method != "GET" or u.path != "/api/sports/health":
                return self._send(503, {"error": "sports_busy"})
        cors, ok = self._cors()
        body = b""
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > BODY_MAX:
                self.close_connection = True
                return self._send(413 if n > BODY_MAX else 400, {"error": "body_too_large" if n > 0 else "bad_length"},
                                  headers=cors)
            # bug sweep 2026-11-06 #11: drain the body before ANY early answer (health, admin/ops 403, flag off) - unread
            # bytes on a kept-alive connection were parsed as the next request (desync / request smuggling). A chunked
            # body is never parsed here, so that connection is closed after the answer.
            if self.headers.get("Transfer-Encoding"):
                self.close_connection = True
            try:
                body = self.rfile.read(n) if n else b""
            except (OSError, socket.timeout):
                self.close_connection = True
                return
            if len(body) != n:                          # client sent less than it said: nothing left to trust
                self.close_connection = True
                return
        if not ok:
            self.close_connection = True
            with _SLOCK:
                STATS["forbidden_origin"] += 1
            return self._send(403, {"error": "origin_not_allowed"})
        if u.path == "/api/sports/health":
            if self.headers.get("User-Agent") != service_life.ASKER:
                service_life.answered()
            return self._send(200, {"ok": not _STATE["draining"], "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:40], "version": VERSION,
                                    "store_ready": web.store.db_path().exists()}, headers=cors)
        claims, why = None, "missing"
        tok = authtoken.bearer(self.headers.get("Authorization"))
        if tok:
            try:
                claims = authtoken.verify(tok)
            except authtoken.TokenError as e:
                why = e.reason
        # delacct-1224: a token from before the member deleted the account data, and the token of a deletion anywhere but there
        if claims and (u.path != member_delete.ROUTE if "delete" in claims else member_delete.refused(claims["sub"], claims["iat"])):
            claims, why = None, "deleted"
        admin_header = self.headers.get("X-Admin-Token")
        ops_admin = bool(admin_header and os.environ.get("ADMIN_TOKEN")
                         and __import__("hmac").compare_digest(admin_header.encode("utf-8", "replace"),
                                                               os.environ["ADMIN_TOKEN"].encode("utf-8")))
        if u.path == "/api/sports/admin/ops":
            if ops_admin or (claims and claims["role"] == "admin"):
                return self._send(200, ops_with_alerts(), headers=cors)
            return self._send(403, {"error": "admin_only"}, headers=cors)
        if u.path == SWITCHES_PATH and method == "GET":     # same auth as /admin/ops
            if ops_admin or (claims and claims["role"] == "admin"):
                return self._send(200, scout_flags.effective(scout_flags.SPORTS), headers=cors)
            return self._send(403, {"error": "admin_only"}, headers=cors)
        if u.path == "/api/sports/admin/kalshi_series" and method == "GET":     # same auth: the daily list of Kalshi's sports series
            if ops_admin or (claims and claims["role"] == "admin"):
                return self._send(200, __import__("sports.kalshi_feed", fromlist=["x"]).catalogue(), headers=cors)
            return self._send(403, {"error": "admin_only"}, headers=cors)
        if u.path == RO1_SUMMARY_PATH and method == "GET" and ro1_summary_on():   # same auth as /admin/ops
            if ops_admin or (claims and claims["role"] == "admin"):
                code, data = ro1_summary()
                return self._send(code, data, headers=cors)
            return self._send(403, {"error": "admin_only"}, headers=cors)
        if u.path == "/api/sports/admin/hardrock/collect" and method in ("GET", "POST"):
            from .api_hardrock import collector_authorized
            if collector_authorized(self.headers):
                claims = {"sub": "hardrock-collector", "role": "admin"}
        if u.path == "/api/sports/admin/history/collect" and method in ("GET", "POST"):
            from .api_history_handoff import authorized
            if authorized(self.headers):
                claims = {"sub": "sport-history-collector", "role": "admin"}
        if u.path == "/api/sports/admin/history/existing" and method in ("GET", "POST") and \
                os.environ.get("SCOUT_EXISTING_HISTORY_IMPORT") == "1":
            from .api_existing_history import authorized as existing_authorized
            if existing_authorized(self.headers):
                claims = {"sub": "existing-history-collector", "role": "admin"}
        if claims is None and web.public_open(u.path, method):     # PUBLIC_WHEN flag on: no token needed
            claims = {"sub": None, "role": None}
        if claims is None:
            with _SLOCK:
                STATS["unauthorized"] += 1
            if method == "POST":
                self.close_connection = True
            code = 503 if why == "not_configured" else 401
            return self._send(code, {"error": "sports_auth_not_configured" if code == 503 else "members_only",
                                     "why": why}, headers=cors)
        if not flags.on("SPORTS_API"):
            return self._send(404, {"error": "not found"}, headers=cors)
        q ={k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/sports/kalshi/live" and method == "GET":     # kalshi-live-1230: the stream's NBA and NFL prices, for the web service's Kalshi tab
            from . import kalshi_feed
            return self._send(200, kalshi_feed.live_body(), "application/json", cors)
        req = web.Request(path=u.path, query=q, method=method, body=body, member=claims["sub"], role=claims["role"], delete=claims.get("delete"))
        self._member_ok = True
        if u.path == "/api/sports/board" and _kalshi_keyed():
            cors = dict(cors or {}, **{"X-Kalshi-Feed": "1"})           # the web service asks for the stream's prices only when it reads this
        try:
            code, data, ctype = web.dispatch(req)
        except Exception as e:                          # noqa: BLE001 - one route's failure is that route's 503
            sys.stderr.write(f"  sports route {u.path} failed: {type(e).__name__}: {str(e)[:200]}\n")
            code, data, ctype = 503, {"error": "sports_unavailable"}, "application/json"
        return self._send(code, data, ctype, cors)


class Server(ThreadingHTTPServer):
    """ThreadingHTTPServer with a HARD concurrency cap: at most THREADS requests run; a connection that cannot get a
    slot within QUEUE_S gets a canned 503 on the accept thread and is closed (no unbounded thread / memory growth)."""
    daemon_threads = True
    request_queue_size = 1024
    allow_reuse_address = True

    def __init__(self, addr, handler=Handler, threads=None):
        super().__init__(addr, handler)
        self.slots = threading.BoundedSemaphore(threads or THREADS)
        # The platform's health check (render healthCheckPath) must not depend on request capacity: slow reads or
        # idle keep-alive connections holding every slot answered it with the canned 503, which reads as an
        # unhealthy instance. Two reserved slots serve that one route, one answer per connection.
        self.health_slots = threading.BoundedSemaphore(2)
        self._health_handler = type("HealthHandler", (handler,), {"one_shot": True})

    @staticmethod
    def _is_health(request):
        try:
            request.settimeout(0.05)                    # the accept thread waits at most this long for the first bytes
            return request.recv(64, socket.MSG_PEEK).startswith(b"GET /api/sports/health")
        except (OSError, ValueError):
            return False

    def process_request(self, request, client_address):
        if _STATE["draining"] or not self.slots.acquire(timeout=QUEUE_S):
            if not _STATE["draining"] and self._is_health(request) and self.health_slots.acquire(blocking=False):
                with _SLOCK:
                    STATS["health_bypass"] += 1
                try:
                    request.settimeout(5)
                    threading.Thread(target=self._run_health, args=(request, client_address), daemon=True).start()
                except (OSError, RuntimeError):
                    self.health_slots.release()
                    self.shutdown_request(request)
                return
            with _SLOCK:
                STATS["rejected_busy"] += 1
            try:
                request.sendall(BUSY_RESPONSE)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        with _SLOCK:
            STATS["inflight"] += 1
            STATS["peak_inflight"] = max(STATS["peak_inflight"], STATS["inflight"])
        try:
            request.settimeout(30)                      # an idle kept-alive / slow client frees its slot
        except OSError:
            pass
        try:
            threading.Thread(target=self._run, args=(request, client_address), daemon=True).start()
        except RuntimeError:                            # no thread could start: give the slot back (it leaked before)
            with _SLOCK:
                STATS["inflight"] -= 1
            self.slots.release()
            self.shutdown_request(request)

    def _run_health(self, request, client_address):
        try:
            self._health_handler(request, client_address, self)
        except Exception:                               # noqa: BLE001
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            self.health_slots.release()

    def _run(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:                               # noqa: BLE001
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            with _SLOCK:
                STATS["inflight"] -= 1
            self.slots.release()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if not isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, socket.timeout)):
            sys.stderr.write(f"  sports service error: {type(exc).__name__}: {str(exc)[:200]}\n")


# ------------------------------------------------------------------------------------------- memory watchdog
def tune_allocator(libc=None):
    """Cap glibc's malloc arenas at ARENA_MAX before the request threads start (membudget.tune_allocator's rule).
    -> the cap set, or None (off / not glibc)."""
    if ARENA_MAX <= 0:
        ALLOC["platform"] = "off"
        return None
    try:
        import ctypes
        libc = libc or ctypes.CDLL("libc.so.6")
        ALLOC["arena_max"] = ARENA_MAX if libc.mallopt(-8, ARENA_MAX) == 1 else None     # M_ARENA_MAX
        ALLOC["platform"] = "glibc"
    except (OSError, AttributeError):
        ALLOC["platform"] = "no glibc - not tuned"
    return ALLOC["arena_max"]


def _malloc_info():
    """glibc mallinfo2 (2.33+): heap in use vs free-but-held vs mmapped, MB - None off glibc / older glibc."""
    try:
        import ctypes

        class MI2(ctypes.Structure):
            _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks",
                                                        "fsmblks", "uordblks", "fordblks", "keepcost")]
        f = ctypes.CDLL("libc.so.6").mallinfo2
        f.restype = MI2
        m = f()
        mb = 1e6
        return {"arena_mb": round(m.arena / mb, 1), "in_use_mb": round(m.uordblks / mb, 1),
                "free_held_mb": round(m.fordblks / mb, 1), "mmapped_mb": round(m.hblkhd / mb, 1),
                "top_releasable_mb": round(m.keepcost / mb, 1)}
    except (OSError, AttributeError):
        return None


def _holders():
    """sched-sweep-1212 (admin diagnostics): the service's own bounded caches, read through sys.modules (nothing is
    imported here). Each part optional; never raises."""
    d = {}

    def mod(name):
        return sys.modules.get(f"sports.{name}")
    for key, fn in (
            ("board_cache", lambda: mod("api_board").cache_info()),
            ("parsed_snapshots", lambda: len(mod("api_board")._PARSED)),
            ("compare_index", lambda: {lg: len(v[1]) for lg, v in list(mod("api_compare")._INDEX.items())}),
            ("line_moves_cache", lambda: len(mod("line_moves")._CACHE)),
            ("archive_files_mb", lambda: round(mod("archive").FILES.size / 1e6, 1)),
            ("python_blocks", sys.getallocatedblocks),
            ("malloc", _malloc_info),
            ("alloc", lambda: dict(ALLOC))):
        try:
            d[key] = fn()
        except Exception:                               # noqa: BLE001 - a module not loaded yet / renamed field
            d[key] = None
    return d


def _exit_detail(mb):
    """What the service held when the watchdog fired (every part optional; never raises)."""
    d = {"rss_mb": round(mb or 0, 1), "max_mb": MAX_MB, "inflight": STATS.get("inflight"),
         "serving": sorted(_PATHS.values())[:40]}
    for name, fn in (("web_cache", web.cache_stats), ("encoded_bodies", lambda: len(_ENC)),
                     ("encoded_bytes", lambda: sum(len(v) for v in list(_ENC.values()))),
                     ("children", lambda: {k: v.get("rss_mb") for k, v in (scheduler_state().get("jobs") or {}).items()
                                           if v.get("pid")})):
        try:
            d[name] = fn()
        except Exception:                               # noqa: BLE001
            d[name] = None
    try:
        from . import expansion_board
        d["expansion_prepared"] = len(expansion_board._PREPARED)
    except Exception:                                   # noqa: BLE001
        pass
    d["holders"] = _holders()                           # sched-sweep-1212: live vs retained memory, per cache
    return d


def _record_exit(reason, mb=None, wait_s=3.0, **more):
    """Write the exit record from a daemon thread and wait at most wait_s: a lock held by a request thread or a slow
    disk never stops the process from exiting."""
    t = threading.Thread(target=lambda: service_life.exit_record(reason, **{**_exit_detail(mb if mb is not None else rss_mb()), **more}),
                         daemon=True, name="sports-exit-record")
    t.start()
    t.join(wait_s)


def _on_sigterm(signum, frame):
    """Render stops (deploys, restarts it starts) arrive as SIGTERM: record them so the next boot can tell them from an
    OOM kill / crash ("unclean"), then terminate exactly as before. doubt: Render asks a service that stopped answering in the same way."""
    import signal
    doubt = "it was already ending itself" if _STATE["draining"] else service_life.stop_doubt()
    _STATE["draining"] = True
    _record_exit("sigterm", wait_s=2.0, doubt=doubt)
    _stop_children()
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTERM)
    # audit-1215 #68: as PID 1 (Dockerfile.sports exec-form CMD) a default-action signal to itself is ignored inside its
    # own PID namespace, so the re-kill above returns and the process lingered until the platform's SIGKILL. Not PID 1:
    # it already died at the kill and never gets here. 143 = 128 + SIGTERM, the status the default action reports.
    time.sleep(2.0)
    os._exit(143)


def _stop_children(join_s=None):
    """sg-stability 2026-11-20: a deploy's SIGTERM reaches the job children too: the scheduler stops starting jobs and
    gives every running child SIGTERM plus a grace (Scheduler.terminate_all) before the kill, inside Render's shutdown
    window. Never raises; returns at most join_s (grace + 2 s) later."""
    _KALSHI_FEED["stop"].set()
    sch, t, feed = _SCHED.get("obj"), _SCHED.get("thread"), _KALSHI_FEED["thread"]
    try:
        grace = float(os.environ.get("SPORTS_CHILD_TERM_GRACE_S", "8"))
        until = time.monotonic() + (grace + 2.0 if join_s is None else join_s)
        if sch is not None:
            sch.stop()
        # the feed's thread ends its one child in the same time: asked, 5 s, killed (kalshi_feed._end)
        for x in (t if sch is not None else None, feed):
            if x is not None and x.is_alive() and x is not threading.current_thread():
                x.join(max(0.0, until - time.monotonic()))
    except Exception:                                   # noqa: BLE001 - the exit itself must never be blocked
        pass


HIGH_EVERY_S = 600.0                                    # at most one high-water record per 10 min
_HIGH = {"at": 0.0}


def _note_high(mb, now=None):
    """SO-5 (sweep 2026-11-23): RSS passed the trim threshold - record what the service holds now (the exit record's cheap
    fields; no heap walk) from a daemon thread, so a lock held by a request never delays the watchdog. -> True when started."""
    now = time.time() if now is None else now
    if now - _HIGH["at"] < HIGH_EVERY_S:
        return False
    _HIGH["at"] = now
    try:
        def run():
            rec = service_life.high_water(_exit_detail(mb), now)
            if rec is not None:
                sys.stderr.write(f"sports service rss {mb:.0f} MB > {TRIM_FRAC * MAX_MB:.0f} MB: serving {rec.get('serving')}\n")
        threading.Thread(target=run, daemon=True, name="sports-rss-high").start()
        return True
    except Exception:                                   # noqa: BLE001 - never break the watchdog
        return False


def _trim(mb):
    """malloc_trim and the RSS after it (ALLOC counts the trims and the last one's saving)."""
    if not service_life.trim():
        return mb
    after = rss_mb()
    ALLOC["trims"] += 1
    if mb and after:
        ALLOC["last_trim_freed_mb"] = round(mb - after, 1)
    return after


def _collect():
    """gc.collect() for the over-max path (svc-1220); never raises."""
    try:
        import gc
        gc.collect()
    except Exception:                                   # noqa: BLE001 - never break the watchdog
        pass


def _over_exit(mb):
    """svc-1220 (SVC-1): True when this sample (taken after the trim) ends the service. Above HARD_FRAC x MAX_MB at
    once; above MAX_MB only on the OVER_SAMPLES-th consecutive sample (OVER_SAMPLES=1: the first, as before). A sample at
    or under MAX_MB ends the run and counts it as a transient peak. Never while already draining."""
    if _STATE["draining"]:
        return False
    if not mb:                                          # review: a failed RSS read is no sample - the run neither
        return False                                    # counts nor resets (a read blip never delays a real exit)
    if mb <= MAX_MB:
        if WATCH["over_run"]:
            WATCH["transient_peaks"] += 1
        WATCH["over_run"] = 0
        return False
    WATCH["over_run"] += 1
    WATCH["last_transient_mb"] = round(mb, 1)
    if mb > HARD_FRAC * MAX_MB or WATCH["over_run"] >= OVER_SAMPLES:
        return True
    sys.stderr.write(f"sports service rss {mb:.0f} MB > {MAX_MB} MB: sample {WATCH['over_run']} of {OVER_SAMPLES}, "
                     "watching before a restart\n")
    return False


def _watchdog(srv, every=5.0):
    last_trim = 0.0
    while True:
        time.sleep(every)
        mb = rss_mb()
        service_life.sample(mb)
        if mb and mb > TRIM_FRAC * MAX_MB:
            _note_high(mb)
        # sched-sweep-1212: a trim every TRIM_EVERY_S whatever the RSS (0 = only above TRIM_FRAC, as before)
        if mb and (mb > TRIM_FRAC * MAX_MB or TRIM_EVERY_S > 0) and \
                time.time() - last_trim >= max(60.0, TRIM_EVERY_S):
            last_trim = time.time()                     # freed heap back to the OS before deciding to restart
            mb = _trim(mb)
        if mb and mb > MAX_MB and not _STATE["draining"] and TRIM_EVERY_S > 0 and time.time() - last_trim >= 5:
            last_trim = time.time()                     # sched-sweep-1212: one last trim before a drain-and-restart
            if OVER_SAMPLES > 1 and mb <= HARD_FRAC * MAX_MB:
                _collect()                              # svc-1220: free cyclic garbage before the trim (over-max path only)
            mb = _trim(mb)
        if _over_exit(mb):
            sys.stderr.write(f"sports service rss {mb:.0f} MB > {MAX_MB} MB: draining for a restart\n")
            _STATE["draining"] = True                   # stop taking work first; the record can never delay the exit
            _record_exit("rss_over_max", mb)
            deadline = time.time() + 20
            _stop_children()                            # audit-1215 #10: children get SIGTERM + grace, as on a deploy
            while STATS["inflight"] > 0 and time.time() < deadline:
                time.sleep(0.2)
            os._exit(3)                                 # Render restarts the service


# --------------------------------------------------------------------------------------- ingestion supervisor
def backoff(attempt, base=30.0, cap=900.0):
    return min(cap, base * (2 ** attempt)) * (0.5 + random.random() / 2)


def schedule():
    """The worker-side job table (sports/scheduler.py default_jobs: cadence, memory cap, class, flag)."""
    from . import scheduler
    return scheduler.default_jobs()


def supervise(stop=None, jobs=None):
    """Start the ONE scheduler thread (memory-reservation queue over every job whose flag is on). -> Scheduler."""
    from . import scheduler
    from . import config
    # recent run times persist across deploys (the drain fill-in rule needs them at once; review 2026-11-09)
    sch = scheduler.Scheduler(jobs=jobs, runs_path=config.DATA_DIR / "scheduler_runs.json")
    if stop is not None:
        sch.stop_ev = stop
    t = threading.Thread(target=sch.run, daemon=True, name="sports-scheduler")
    t.start()
    _SCHED.update(obj=sch, thread=t, started=time.time())
    return sch


_KALSHI_FEED = {"stop": threading.Event(), "thread": None}


def _kalshi_keyed():
    from . import kalshi_feed
    return kalshi_feed.on() and kalshi_feed.has_key()


def start_kalshi_feed():
    """kalshi-live-1230: Kalshi's price stream in one child process (sports/kalshi_feed.py). Without the key or with the switch off: nothing."""
    from . import kalshi_feed
    if not _kalshi_keyed():
        return
    _KALSHI_FEED["thread"] = threading.Thread(target=kalshi_feed.supervise, args=(_KALSHI_FEED["stop"],), daemon=True, name="kalshi-feed")
    _KALSHI_FEED["thread"].start()


def serve(host="0.0.0.0", port=None):
    port = int(port or os.environ.get("PORT", "10000"))
    os.environ.pop("_SCOUT_KALSHI_KEYED", None)         # kalshi_feed.KEYED is this service's word to its workers: here only the key counts
    tune_allocator()                                    # sched-sweep-1212: before the request threads start
    srv = Server((host, port))
    boot = service_life.boot(VERSION)                   # names the previous exit (or "unclean") on disk + in ops
    if boot and boot.get("previous_exit") == "unclean":
        sys.stderr.write("sports service: previous run ended without an exit record (OOM kill / crash / host restart)\n")
    try:
        import signal
        signal.signal(signal.SIGTERM, _on_sigterm)
    except (ValueError, AttributeError, OSError):          # not the main thread / platform without it: no record
        pass
    threading.Thread(target=_watchdog, args=(srv,), daemon=True, name="sports-watchdog").start()
    supervise()
    start_kalshi_feed()
    print(f"scout sports service {VERSION} on {host}:{srv.server_address[1]} (threads {THREADS}, db pool "
          f"{web.DB_POOL}, token {'set' if authtoken.configured() else 'NOT SET - every request refused'})",
          flush=True)
    return srv


def check(url):
    """On-call / cron check: python -m sports.service --check https://scout-sports-api.onrender.com
    (needs ADMIN_TOKEN in the environment). Prints the alerts; exit 2 on a page, 1 on a warning, 0 when clean."""
    import urllib.request
    req = urllib.request.Request(url.rstrip("/") + "/api/sports/admin/ops",
                                 headers={"X-Admin-Token": os.environ.get("ADMIN_TOKEN", "")})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            o = json.loads(r.read())
    except Exception as e:                              # noqa: BLE001
        print(json.dumps({"level": "page", "code": "service_unreachable", "detail": f"{type(e).__name__}: {e}"}))
        return 2
    for a in o.get("alerts", []):
        print(json.dumps(a, default=str))
    levels = {a["level"] for a in o.get("alerts", [])}
    return 2 if "page" in levels else 1 if levels else 0


# owner 2026-11-05: these display-only switches are ON unless Render says otherwise ("0"/"off"); set when the service runs (its
# scheduled jobs inherit them), never on import, so tests keep their explicit off checks. SCOUT_BOARD_H2H is read by the sheets job.
# The list itself, with what each one does, is scout_flags/__init__.py (one list for both Render services).
DEFAULT_ON = scout_flags.names(scout_flags.SPORTS, when=scout_flags.START)


# Server-only defaults. A local replay must still opt into each policy.
# These flags do not change model weights, stake schedules or grade bands.
OFFER_CONTROLS = {
    "team_rosters": "SPORTS_AUDIT1215_ROSTER",
    "prizepicks_complete": "SPORTS_AUDIT1215_PP_COMPLETE",
    "underdog_complete": "SPORTS_UD_COMPLETE_1215",
    "soccer_retries": "SPORTS_AUDIT1215_FOTMOB_PENDING",
    "price_cutoff": "SPORTS_AUDIT1215_QUOTE_SEEN",
}


def offer_controls(env=os.environ):
    return {k: env.get(flag, "").strip().lower() in ("1", "true", "yes", "on")
            for k, flag in OFFER_CONTROLS.items()}


def apply_default_flags(env=os.environ):
    scout_flags.apply(scout_flags.SPORTS, env)


_WARM_LOCK = threading.Lock()
_WARM_STARTED = False


def start_record_warmer():
    """Only the HTTP process starts this thread. Keep imports and reads off startup.
    A full record read can outlast the hub timeout. Refresh one sport at a time
    before expiry, sharing the HTTP single-flight lock.
    """
    global _WARM_STARTED
    if os.environ.get("SPORTS_RECORD_WARM_1221", "1") == "0":
        return

    def run():
        time.sleep(2)
        while True:
            for sport in ("tennis", "soccer"):
                try:
                    from . import expansion_settle
                    if expansion_settle.boards.enabled(sport):
                        expansion_settle._record_response(sport, warm=True)
                except Exception as exc:
                    sys.stderr.write(f"record warm failed {sport} {type(exc).__name__}\n")
            time.sleep(45)

    with _WARM_LOCK:
        if not _WARM_STARTED:
            try:
                threading.Thread(target=run, daemon=True, name="sports-record-warm").start()
                _WARM_STARTED = True
            except RuntimeError:
                sys.stderr.write("record warmer unavailable, serving on demand\n")


def main(argv=None):
    apply_default_flags()
    p = argparse.ArgumentParser(prog="python -m sports.service")
    p.add_argument("--host", default=os.environ.get("SPORTS_SERVICE_HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--check", metavar="URL", help="print the service's alerts and exit (0 clean, 1 warn, 2 page)")
    p.add_argument("cmd", nargs="*", help="snapshots [name ...]: build the prebuilt snapshots now and exit")
    a = p.parse_args(argv)
    if a.check:
        raise SystemExit(check(a.check))
    if a.cmd and a.cmd[0] == "snapshots":
        from . import prebuilt
        rep = prebuilt.build(a.cmd[1:] or None)
        ok = all(r.get("ok") for r in rep.values())
        if ok and rep and len(a.cmd) == 1 and os.environ.get("_SCOUT_RESEARCH_WINDOW"):
            try:
                from . import research_publish
                status = research_publish.after_snapshots()
                if status is not None:
                    print(json.dumps({"research_prebuilt": status}), file=sys.stderr)
            except Exception as exc:
                # An optional directory can never alter the scheduled snapshot result or exit code.
                print(json.dumps({"research_prebuilt": {"error": type(exc).__name__}}), file=sys.stderr)
        print(json.dumps(rep))
        raise SystemExit(0 if ok else 1)
    srv = serve(a.host, a.port)
    start_record_warmer()
    try:
        threading.Thread(target=service_life.ask_forever, args=(srv.server_address[1],), daemon=True, name="sports-own-question").start()
    except RuntimeError:                                # no thread: the next stop is not proven orderly, and is told
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
