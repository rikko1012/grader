"""The sports worker: a separate process for ingestion, settlement and (later) training. Never the web process, never
at import time. Run it as its own service / cron:

  python -m sports.worker migrate                       create / upgrade <SPORTS_DATA_DIR>/canonical.db (additive)
  python -m sports.worker ingest nba nfl [--sources espn,pp,ud,kalshi,injuries,oddsapi,polymarket,books,games]
                                                        one cycle                                     (SPORTS_INGEST)
  python -m sports.worker loop nba nfl --every 10       ingest every N minutes + settle hourly       (SPORTS_INGEST)
  python -m sports.worker books nba nfl                 the books job alone, when a game is due      (SPORTS_INGEST)
  python -m sports.worker settle [nba nfl]              settle stored offers of final games           (SPORTS_INGEST)
  python -m sports.worker settle-post [nba nfl]         model + shadow scorecards (--budget-s)        (SPORTS_INGEST)
  python -m sports.worker results-ledger [nba nfl]      <league>/results.json from the settlements    (SPORTS_INGEST)
                         [--budget-s S] [--full]      incremental within S seconds; --full = old full rebuild
  python -m sports.worker verify nba --date YYYY-MM-DD  Kalshi settled values vs ESPN box scores      (SPORTS_INGEST)
  python -m sports.worker forecast [nba nfl]            sharp-2 market-only research forecasts         (SPORTS_INGEST)
  python -m sports.worker coverage [--json]             coverage report from the store (read-only, no flag)
  python -m sports.worker jobs                          the job ledger
  python -m sports.worker train ...                     refused unless SPORTS_TRAIN=1 (model agents register jobs)

Bounds (environment, with defaults): SPORTS_WORKER_CONCURRENCY=2 parallel jobs; SPORTS_JOB_TIMEOUT_S=300 per job;
SPORTS_JOB_ATTEMPTS=3 with exponential backoff + jitter (net.backoff); SPORTS_WORKER_MAX_MB=768 RSS ceiling (checked
between loop cycles); SPORTS_WORKER_MAX_VM_MB (default: SPORTS_WORKER_MAX_MB) virtual address-space cap (POSIX RLIMIT_AS;
reported "unsupported" on Windows) - virtual size runs well above RSS (thread stacks, allocator arenas, mapped
libraries), so it is sized from VmPeak, never from the RSS budget; store cap (store_cap_mb: SPORTS_STORE_CAP_MB, else
the larger of SPORTS_STORE_MAX_MB=1500 and the disk minus rewrite room) - ingestion
stops writing when everything under SPORTS_DATA_DIR (data_mb: canonical, books, games, cache, ...) reaches it. Per-host
request pacing is net.py's (ESPN 2/s, Kalshi 1/1.5 s, PrizePicks 1/2 s, Underdog 1/s).

Jobs are idempotent (job_key includes the source and a time bucket; writes are content-hashed) and resumable (a job
that died 'running' is retried from its saved cursor).

This is the ONE scheduled collector (the sports service's ingest-loop child). Each source is polled here once:
  espn / injuries / pp / ud / kalshi   ESPN events + rosters, the injury report, the pick'em boards, Kalshi props
  oddsapi      The Odds API through books/sources.oddsapi_ingest (credit ledger; events and players resolved)
  polymarket   books/sources.polymarket_ingest
  books        FanDuel / BetRivers own feeds (+ OddsPapi when its guard allows): books/worker.run_once, each game
               read stored as quote history AND as sc-1 offers (books/bridge.py) from the same fetch. Scheduled as
               its OWN light job (`books` command, scheduler "books", every minute on a game day; 2026-11-06) so the
               direct ladder (3 / 5 / 8 min inside 2 / 8 / 24 h) is kept; the ingest-<league> cycles leave it out
               unless SPORTS_BOOKS_JOB=0
  games        sports/games collect.tick: pre-game context (pickcenter, predictor, NWS weather), ESPN-supplied
               DraftKings prop lines, Kalshi game ladders, BPI / FPI, rosters / injuries through the same cached reads
               as above (no second request)
Settlement reads each final box score once and hands the same body to the game store (box score + play-by-play).
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import adapters, cache, config, flags, identity, kalshi, lines, net, settlement, store
from .contracts import now_utc, parse_utc

CONCURRENCY = int(os.environ.get("SPORTS_WORKER_CONCURRENCY", "2"))
JOB_TIMEOUT_S = int(os.environ.get("SPORTS_JOB_TIMEOUT_S", "300"))
JOB_ATTEMPTS = int(os.environ.get("SPORTS_JOB_ATTEMPTS", "3"))
MAX_MB = int(os.environ.get("SPORTS_WORKER_MAX_MB", "768"))           # RSS ceiling (loop exits for a clean restart)


def vm_cap_mb(env=None):
    """Address-space cap (RLIMIT_AS) in MB: SPORTS_WORKER_MAX_VM_MB, else SPORTS_WORKER_MAX_MB (the former single knob,
    so an unset VM value changes nothing). Virtual size is not RSS (thread stacks, allocator arenas, mapped libraries):
    measured 2026-10-24 on real feeds under Starter-like limits (research/results/storage_2026-10-24/constrained.jsonl),
    the scheduler's ingest job peaks at RSS 178-194 MB but VmPeak 240-257 MB; at RLIMIT_AS 220 it died of MemoryError
    at RSS 131 MB without MALLOC_ARENA_MAX=2 and ran pinned at the cap (no headroom) with it."""
    env = os.environ if env is None else env
    return int(env.get("SPORTS_WORKER_MAX_VM_MB") or env.get("SPORTS_WORKER_MAX_MB") or 768)


MAX_VM_MB = vm_cap_mb()
STORE_MAX_MB = float(os.environ.get("SPORTS_STORE_MAX_MB", "1500"))     # raise-only (see store_cap_mb)
DISK_FREE_FLOOR_MB = float(os.environ.get("SPORTS_DISK_FREE_FLOOR_MB", "5000"))
REWRITE_FACTOR = 2.0            # SQLite: a VACUUM needs "as much as twice the size of the original database file" free
_LARGEST = {}                   # data dir -> (monotonic time, largest file MB, its relative path)
LARGEST_TTL_S = 300.0


def _explicit_cap(env=None):
    """SPORTS_STORE_CAP_MB: an explicit cap that wins in BOTH directions (unset by default). None when unset / bad."""
    v = (os.environ if env is None else env).get("SPORTS_STORE_CAP_MB")
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def _scan_sizes(root):
    import stat
    total, best, name = 0, 0, None
    todo = [root]
    while todo:
        folder = todo.pop()
        children = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        info = entry.stat()
                    except FileNotFoundError:
                        continue  # concurrent snapshot replacements and WAL rotation
                    if stat.S_ISDIR(info.st_mode):
                        if not entry.is_symlink():
                            children.append(entry.path)
                    elif stat.S_ISREG(info.st_mode):
                        total += info.st_size
                        if info.st_size > best:
                            best, name = info.st_size, Path(entry.path).relative_to(root).as_posix()
        except FileNotFoundError:
            continue
        todo.extend(reversed(children))
    return total, best, name


def _path_sizes(root):
    tot, best, name = 0, 0, None
    for p in root.rglob("*"):
        try:
            if p.is_file():
                n = p.stat().st_size
                tot += n
                if n > best:
                    best, name = n, p.relative_to(root).as_posix()
        except OSError:
            continue
    return tot, best, name


def data_usage(base=None):
    """ONE walk of the data directory -> (total MB, largest single file MB, its relative path). The largest file is the
    one a SQLite rewrite (VACUUM) would have to copy; the walk refreshes largest_file's cache as it goes."""
    root = Path(base or config.DATA_DIR)
    # Each books pass checks the full disk reserve up to five times. Reuse
    # directory metadata within one check only. Keep each later check live.
    if os.getenv("SPORTS_DISK_SCAN_0102", "1") == "1":
        try:
            tot, best, name = _scan_sizes(root)
        except OSError:
            # Use the original walk if the filesystem cannot be enumerated.
            tot, best, name = _path_sizes(root)
    else:
        tot, best, name = _path_sizes(root)
    _LARGEST[str(root)] = (time.monotonic(), best / 1e6, name)
    return tot / 1e6, best / 1e6, name


def largest_file(base=None, fresh=False):
    """(MB, relative path) of the largest single file under the data directory. Cached LARGEST_TTL_S per directory
    (any data_usage walk refreshes it)."""
    key = str(Path(base or config.DATA_DIR))
    hit = _LARGEST.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < LARGEST_TTL_S:
        return hit[1], hit[2]
    _, mb, name = data_usage(base)
    return mb, name


def store_cap_detail(env_cap=None, base=None, largest_mb=None, explicit=None):
    """How the data-directory cap is derived (store-cap-1210). -> dict with cap_mb, free_mb (None when unreadable),
    rule, and the inputs.

    History: 2026-11-05 SPORTS_STORE_MAX_MB (4,000, sized for the old 5 GB disk) stopped every NBA/NFL feed for ~14 h with
    97 GB free, so the cap became max(SPORTS_STORE_MAX_MB, half the disk) - a round number, not tied to any rewrite.
    2026-12-10 the store reached 44.1 GB of that 52.8 GB cap on the 105.6 GB disk. Why not simply the whole disk: a
    SQLite VACUUM needs up to twice the rewritten file free (temp copy + WAL), and the largest files are canonical.db
    16.9 GB and model/shadow.db 11.7 GB (RETENTION.md section 9 plans an owner-approved VACUUM of shadow.db; games.db is
    VACUUMed automatically by games/backfill_job.compact). So the automatic cap keeps that room free:

        auto = disk total - REWRITE_FACTOR x largest file under the data dir - DISK_FREE_FLOOR_MB
        cap  = SPORTS_STORE_CAP_MB if set (wins both ways)  else  max(SPORTS_STORE_MAX_MB, auto)

    On 2026-12-10 that is 105,583 - 2 x 16,888 - 5,000 = ~66,800 MB. The cap moves down 2 MB for every MB the largest
    file grows, so the room for its rewrite never disappears. SPORTS_STORE_MAX_MB stays raise-only: the live service
    still carries the old small value, and letting it lower the cap would pause ingestion on deploy (the Nov 5 outage).
    Small disks (auto <= 0) keep the configured cap, as before. Independently of the cap, _check_budget pauses at
    DISK_FREE_FLOOR_MB free disk - the hard guard before the disk fills."""
    import shutil
    cap = STORE_MAX_MB if env_cap is None else float(env_cap)
    explicit = _explicit_cap() if explicit is None else explicit
    out = {"configured_mb": cap, "explicit_mb": explicit, "free_floor_mb": DISK_FREE_FLOOR_MB,
           "rewrite_factor": REWRITE_FACTOR}
    try:
        du = shutil.disk_usage(str(base or config.DATA_DIR))
    except OSError:
        out.update(cap_mb=explicit if explicit is not None else cap, free_mb=None, rule="no_disk_reading")
        return out
    out.update(disk_total_mb=du.total / 1e6, free_mb=du.free / 1e6)
    if explicit is not None:
        out.update(cap_mb=explicit, rule="SPORTS_STORE_CAP_MB")
        return out
    name = None
    if largest_mb is None:
        try:
            largest_mb, name = largest_file(base)
        except OSError:
            largest_mb = 0.0
    auto = du.total / 1e6 - REWRITE_FACTOR * largest_mb - DISK_FREE_FLOOR_MB
    out.update(largest_file_mb=largest_mb, largest_file=name, auto_mb=auto)
    out.update(cap_mb=max(cap, auto), rule="disk_minus_rewrite_room" if auto > cap else "SPORTS_STORE_MAX_MB")
    return out


def store_cap_mb(env_cap=None, base=None, largest_mb=None):
    """The data-directory cap ingestion pauses at (derivation: store_cap_detail). -> (cap_mb, free_mb or None)."""
    d = store_cap_detail(env_cap, base, largest_mb)
    return d["cap_mb"], d["free_mb"]
SETTLE_LOOKBACK_DAYS = 4                 # box scores re-read for corrections this long after a game
SETTLE_FLOOR = os.environ.get("SPORTS_SETTLE_FLOOR", "2026-10-20T00:00:00Z")   # catch-up reaches back to here
SETTLE_CATCHUP_MAX = int(os.environ.get("SPORTS_SETTLE_CATCHUP_MAX", "40"))  # older unsettled games per run
CLOSINGS_BUDGET_S, CLOSINGS_SHARE = 120.0, 0.2   # lu-1 closings index slice of each settle-post run (line_vs_usual.py)
CLOSINGS_MANUAL_S = 30.0                 # lu-1 slice when no job budget is given (a manual `settle` without --no-post)
WINDOW_DAYS = {"nba": 2, "wnba": 2, "cbb": 2, "nfl": 7, "cfb": 7}
SOURCES = ("espn", "pp", "ud", "kalshi", "injuries", "oddsapi", "polymarket", "books", "games")
# cmd_ingest runs leagues on parallel threads; the books job and the game tick share per-process leases and
# league-independent work (blocked-book probes, holds), so they run one league at a time, as one pass did before
_COLLECT_LOCK = threading.Lock()
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports"


class BudgetExceeded(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------------ resources
def apply_memory_cap(mb=MAX_VM_MB):
    try:
        import resource
    except ImportError:
        return "unsupported (no resource module on this OS)"
    lim = int(mb) * 1024 * 1024
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (lim if hard == resource.RLIM_INFINITY else min(lim, hard), hard))
    return f"RLIMIT_AS {mb} MB"


def rss_mb():
    try:
        with open("/proc/self/statm") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, AttributeError):
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return None
        return pmc.WorkingSetSize / 1e6
    except Exception:                                   # noqa: BLE001 - measurement only
        return None


# ------------------------------------------------------------------------------------------------------ job ledger
class Jobs:
    """A resumable, idempotent job ledger in the canonical store (table jobs)."""

    def __init__(self, con, attempts=JOB_ATTEMPTS, timeout_s=JOB_TIMEOUT_S, sleep=time.sleep):
        self.con, self.attempts, self.timeout_s, self.sleep = con, attempts, timeout_s, sleep
        self.lock = threading.Lock()
        self._deferred = {}                              # key -> ledger fields a timed-out attempt could not write yet

    def _row(self, key):
        r = self.con.execute("SELECT * FROM jobs WHERE job_key = ?", (key,)).fetchone()
        return dict(r) if r else None

    def _set(self, key, **kw):
        # the store's write lock first (same order as write_tx callers): a ledger commit can never land inside another
        # thread's BEGIN IMMEDIATE batch on the shared connection (bug sweep 2026-11-06 #12)
        with store._WRITE_LOCK, self.lock:
            self._flush_deferred_locked()
            self._write_locked(key, kw)

    def _write_locked(self, key, kw):
        cols = ", ".join(f"{k} = ?" for k in kw)
        self.con.execute(f"UPDATE jobs SET {cols} WHERE job_key = ?", list(kw.values()) + [key])
        self.con.commit()

    def _flush_deferred_locked(self):
        while self._deferred:
            k, kw = self._deferred.popitem()
            self._write_locked(k, kw)

    LEDGER_WAIT_S = 2.0                                  # longest a timed-out run() waits for the write lock

    def _set_nowait(self, key, wait_s=None, **kw):
        """Record without blocking the caller for long (bug sweep #12 review): the timed-out job's thread may hold the
        store write lock inside a long write_tx. If the lock is not free within wait_s, the fields are kept in memory
        and written by the next ledger write (or flush()). -> True if written now."""
        if not store._WRITE_LOCK.acquire(timeout=self.LEDGER_WAIT_S if wait_s is None else wait_s):
            with self.lock:
                self._deferred[key] = dict(self._deferred.get(key, {}), **kw)
            return False
        try:
            with self.lock:
                self._flush_deferred_locked()
                self._write_locked(key, kw)
            return True
        finally:
            store._WRITE_LOCK.release()

    def flush(self, wait_s=0.0):
        """Write any deferred ledger rows if the store write lock is free within wait_s. -> rows still deferred."""
        if self._deferred and store._WRITE_LOCK.acquire(timeout=max(wait_s, 0.001)):
            try:
                with self.lock:
                    self._flush_deferred_locked()
            finally:
                store._WRITE_LOCK.release()
        return len(self._deferred)

    def cursor(self, key):
        r = self._row(key)
        return json.loads(r["cursor"]) if r and r.get("cursor") else None

    def save_cursor(self, key, cur):
        self._set(key, cursor=json.dumps(cur), heartbeat_at=now_utc())

    def run(self, key, job, fn):
        """Run fn(ctx) once for job_key. done -> skipped (idempotent). failed / dead 'running' -> retried (resumable:
        ctx.cursor holds the saved progress). -> {"state", "result"|"error", "attempts"}.
        A TIMED-OUT attempt is never retried in this process: its thread cannot be stopped and is still running on the
        shared connection, so a retry would run beside it (bug sweep 2026-11-06 #12). The job is recorded failed and a
        later run (a new process) resumes it from its cursor."""
        with store._WRITE_LOCK, self.lock:
            r = self._row(key)
            if r is None:
                self.con.execute("INSERT INTO jobs (job_key, job, state, attempts, created_at) VALUES (?,?,?,?,?)",
                                 (key, job, "pending", 0, now_utc()))
                self.con.commit()
                r = self._row(key)
        if r["state"] == "done":
            return {"state": "skipped", "result": json.loads(r["result"] or "null"), "attempts": r["attempts"]}
        attempts = r["attempts"]
        last_err = None
        while attempts < self.attempts:
            attempts += 1
            self._set(key, state="running", attempts=attempts, started_at=now_utc(), heartbeat_at=now_utc(), error=None)
            ctx = JobContext(self, key)
            ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"job-{job}")
            try:
                result = ex.submit(fn, ctx).result(timeout=self.timeout_s)
            except FutTimeout:
                last_err = f"timeout after {self.timeout_s}s"
                written = self._set_nowait(key, state="failed", error=last_err, finished_at=now_utc())
                out = {"state": "failed", "error": last_err, "attempts": attempts, "still_running": True}
                if not written:
                    out["ledger_deferred"] = True        # the job still holds the write lock; written on the next write
                return out
            except (BudgetExceeded, flags.FlagOff) as e:
                self._set(key, state="failed", error=str(e)[:500], finished_at=now_utc(), attempts=self.attempts)
                return {"state": "failed", "error": str(e), "attempts": attempts}
            except Exception as e:                      # noqa: BLE001 - recorded, retried with jitter
                last_err = f"{type(e).__name__}: {str(e)[:300]}"
            else:
                self._set(key, state="done", result=json.dumps(result, default=str)[:20000], finished_at=now_utc())
                return {"state": "done", "result": result, "attempts": attempts}
            finally:
                ex.shutdown(wait=False, cancel_futures=True)  # a hung source call never blocks the worker loop
            self._set(key, state="failed", error=last_err, finished_at=now_utc())
            if attempts < self.attempts:
                self.sleep(net.backoff(attempts - 1, base=2.0, cap=20.0))
        return {"state": "failed", "error": last_err, "attempts": attempts}

    def list(self, limit=50):
        return [dict(r) for r in self.con.execute("SELECT job_key, job, state, attempts, error, started_at, "
                                                  "finished_at FROM jobs ORDER BY created_at DESC LIMIT ?",
                                                  (limit,)).fetchall()]


class JobContext:
    def __init__(self, jobs, key):
        self.jobs, self.key = jobs, key
        self.cursor = jobs.cursor(key)

    def checkpoint(self, cur):
        self.cursor = cur
        self.jobs.save_cursor(self.key, cur)


def bucket(minutes, now=None):
    t = now or datetime.now(timezone.utc)
    b = int(t.timestamp() // (minutes * 60))
    return datetime.fromtimestamp(b * minutes * 60, tz=timezone.utc).strftime("%Y%m%dT%H%M")


def data_mb():
    """Every file under SPORTS_DATA_DIR - the disk that fills: canonical.db AND books.db / games.db (written by this
    loop since the books + games sources joined it), cache, forecasts, snapshots, spools. sports/RETENTION.md."""
    return data_usage()[0]


def _check_budget():
    mb, largest_mb, _ = data_usage()                    # one walk: the total AND the largest file the cap leaves room for
    cap, free = store_cap_mb(None, None, largest_mb)
    if mb > cap:
        raise BudgetExceeded(f"sports data {mb:.0f} MB > cap {cap:.0f} MB: ingestion paused (canonical.db {store.size_mb():.0f} MB)")
    if free is not None and free < DISK_FREE_FLOOR_MB:
        raise BudgetExceeded(f"disk free {free:.0f} MB < floor {DISK_FREE_FLOOR_MB:.0f} MB: ingestion paused")


# --------------------------------------------------------------------------------------------------------- fetches
def _espn_teams(lg):
    sp, l2 = lg["espn"]
    body = cache.fetch("espn:teams", lg["key"], 86400, lambda: net.get_json(f"{ESPN_SITE}/{sp}/{l2}/teams"))
    out = []
    for t in ((body.get("sports") or [{}])[0].get("leagues") or [{}])[0].get("teams") or []:
        t = t.get("team") or {}
        out.append({"id": t.get("id"), "abbr": t.get("abbreviation"), "name": t.get("displayName")})
    return out


def _espn_roster(lg, espn_team_id):
    sp, l2 = lg["espn"]
    # The optional stats file must be safe for its full 40-minute lifetime.
    # A response fetched every 12 hours therefore left a hole every cycle.
    # Let the normal roster job fill it ahead of time. Never re-stamp an
    # old body or use it beyond the existing 12-hour hard limit.
    early = (lg["key"] in ("nba", "nfl") and
             os.environ.get("SPORTS_ROSTER_EARLY_1213", "1").strip().lower() in ("1", "true", "yes", "on"))
    key = f"{lg['key']}:{espn_team_id}"
    keep = _roster_keep_on()
    if keep:
        from . import roster_proof

    def load():
        body = net.get_json(f"{ESPN_SITE}/{sp}/{l2}/teams/{espn_team_id}/roster")
        if keep:
            # Both the game collector and the league resolver fill this cache.
            # Only the actual response can start a new 12h identity window.
            roster_proof.remember(body, lg["key"], espn_team_id, now_utc())
        return body

    try:
        body = cache.fetch("espn:roster", key, (10 if early else 12) * 3600, load)
        if keep and isinstance(body, dict):
            return roster_proof.CachedRoster(body)
        return body
    except net.HttpError as exc:
        if early:
            prior = cache.get("espn:roster", key, 12 * 3600)
            if prior is not None:
                if keep and isinstance(prior, dict):
                    prior = roster_proof.CachedRoster(prior)
                    prior.held = exc
                print(f"Roster refresh deferred for {key}, using existing in-window roster", file=sys.stderr, flush=True)
                return prior
        raise


def _espn_injuries_raw(lg):
    sp, l2 = lg["espn"]
    return cache.fetch("espn:injuries_raw", lg["key"], 1800, lambda: net.get_json(f"{ESPN_SITE}/{sp}/{l2}/injuries"))


# ------------------------------------------------------------------------------------------------------- ingestion
def _stored_events(con, league):
    return {e.event_id: e for _, e in store.events(con, league)}


def cpu_trim_0101_on():
    """G5c (SPORTS_CPU_TRIM_0101, default ON; "0" = exact prior behavior): cut repeated CPU work
    on books resolver builds, skip duplicate _stored_events scans when unchanged."""
    return os.environ.get("SPORTS_CPU_TRIM_0101", "1").strip().lower() not in ("0", "false", "off", "no")


_BOOKS_RESOLVER_TTL_S = 1800.0
_BOOKS_RESOLVER_MAX_BYTES = 4 * 1024 * 1024
_BOOKS_FAST_CTX = threading.local()


def _books_resolver_path(league):
    return config.DATA_DIR / "cache" / f"books-resolver-{league}.json"


def _espn_max_rid(con, league):
    try:
        r = con.execute("SELECT COALESCE(MAX(rid), 0) FROM records WHERE source='espn' AND league=?", (league,)).fetchone()
        return int(r[0]) if r else 0
    except sqlite3.Error:
        return None


def _resolver_cache_load(league, sig):
    from . import contracts
    path = _books_resolver_path(league)
    try:
        if not path.is_file() or path.stat().st_size > _BOOKS_RESOLVER_MAX_BYTES:
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(doc, dict) or doc.get("v") != 1 or doc.get("league") != league
                or doc.get("sig") != sig):
            return None
        if not 0 <= time.time() - float(doc.get("at") or 0) <= _BOOKS_RESOLVER_TTL_S:
            return None
        events = [contracts.Event.from_dict(e) for e in doc["events"]]
        rosters = identity.Rosters()
        for team, entries in (doc.get("rosters") or {}).items():
            for pid, name in entries:
                rosters.add(team, pid, name)
        return events, rosters, int(doc.get("teams_n") or 0)
    except Exception:  # noqa: BLE001 - corrupt/stale cache rebuilds cleanly
        return None


def _resolver_cache_save(league, sig, all_events, roster_entries, teams_n):
    path = _books_resolver_path(league)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({
            "v": 1, "league": league, "sig": sig, "at": time.time(), "teams_n": teams_n,
            "events": [e.to_dict() for e in all_events],
            "rosters": roster_entries,
        }, separators=(",", ":"))
        if len(payload) > _BOOKS_RESOLVER_MAX_BYTES:
            return
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - optional cache never breaks ingestion
        pass


def _page_mark(body):
    """Fingerprint of one ESPN page. Pages are read, marked and dropped one by one: holding them all took the books job
    over its 108 MB cap (live 2027-01-01 18:36Z, three kills)."""
    import hashlib
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _resolver_sig(league, today, keep, rid, raw_teams, board_marks, roster_marks):
    return _page_mark([league, str(today), keep, rid, raw_teams, board_marks, sorted(roster_marks.items())])


def build_resolver(con, lg, observed_at, out, *, books_fast=False):
    """ESPN teams + events (window) + rosters -> Resolver. Stores events / teams / players / memberships."""
    from . import espn
    league = lg["key"]
    trim = cpu_trim_0101_on()
    books_fast = bool(books_fast or getattr(_BOOKS_FAST_CTX, "active", False))
    raw_teams = _espn_teams(lg)
    teams = identity.Teams(league, raw_teams)
    today = datetime.now(timezone.utc).date()
    keep = _roster_keep_on()                            # audit-1215 #15 (SPORTS_AUDIT1215_ROSTER, default off)

    def pages():
        for d in range(-1, WINDOW_DAYS.get(league, 2) + 1):
            day = today + timedelta(days=d)
            body = espn.scoreboard_raw(lg, day)
            at = now_utc()
            # Across UTC midnight this page can fall into the 6h historical cache, outside the active 300s bound.
            if day < parse_utc(at).date() - timedelta(days=1):
                continue
            yield day, body, at

    fast = trim and books_fast
    if fast:
        # The same inputs as the last build? Answered from the pages alone, before canonical.db is touched.
        tids, board_marks, roster_marks = set(), [], {}
        for day, body, _at in pages():
            board_marks.append([str(day), _page_mark(body)])
            for ev in (body.get("events") or []) if isinstance(body, dict) else ():
                for comp in ev.get("competitions") or ():
                    for c in comp.get("competitors") or ():
                        tid_num = (c.get("team") or {}).get("id")
                        if tid_num:
                            tids.add(identity.team_id(league, str(tid_num)))
        body = None
        for tid in sorted(tids):
            try:
                body = _espn_roster(lg, tid.split(":")[-1])
            except (net.HttpError, ValueError):
                roster_marks = None
                break
            if keep and getattr(body, "held", None):
                roster_marks = None
                break
            roster_marks[tid] = _page_mark(body)
        body = None
        max_rid = _espn_max_rid(con, league) if roster_marks is not None else None
        if max_rid is not None:
            cached = _resolver_cache_load(league, _resolver_sig(league, today, keep, max_rid, raw_teams, board_marks,
                                                                roster_marks))
            if cached is not None:
                c_events, c_rosters, c_teams_n = cached
                out["espn_events"] = {"inserted": 0, "duplicate": len(c_events), "revision": 0, "invalid": 0, "cached": True}
                out["espn_rosters"] = {"teams": c_teams_n, "inserted": 0, "duplicate": 0, "revision": 0, "cached": True}
                return adapters.Resolver(league, teams, c_events, c_rosters)
    board_marks = []                                    # of the pages this build really uses; a team on a page without
    roster_marks = dict((roster_marks or {}) if fast else {})     # a usable game keeps its first mark
    prev = _stored_events(con, league)
    batch = adapters.Batch()
    for day, body, at in pages():
        if fast:
            board_marks.append([str(day), _page_mark(body)])
        batch.extend(adapters.espn_events(body, lg, at, prev))
    res = store.put_many(con, batch.records)
    store.quarantine_many(con, batch.quarantine, league, now_utc())
    out["espn_events"] = {k: res[k] for k in ("inserted", "duplicate", "revision", "invalid")}
    events = [r for r in batch.records if r.KIND == "event"]
    rosters = identity.Rosters()
    open_m = {}
    for _, m in _latest_memberships(con, league):
        if m.valid_to is None:
            open_m[m.player_id] = m
    team_ids = sorted({t for e in events for t in (e.home_team_id, e.away_team_id)})
    rb = adapters.Batch()
    failed = []
    for tid in team_ids:
        espn_tid = tid.split(":")[-1]
        try:
            body = _espn_roster(lg, espn_tid)
            if keep and getattr(body, "held", None):
                raise body.held
            if fast:
                roster_marks[tid] = _page_mark(body)
        except (net.HttpError, ValueError) as e:
            if not keep and not isinstance(e, net.HttpError):
                raise
            rb.q("player", "espn", tid, f"roster_fetch_failed: {e}")
            if keep:
                failed.append(tid)
            continue
        at = now_utc()
        if keep:
            from . import roster_proof
            if not roster_proof.members(body, league, espn_tid):
                roster_proof.remember(body, league, espn_tid, at, False)
                rb.q("player", "espn", tid, "roster_fetch_failed: incomplete roster")
                continue
        roster = adapters.espn_roster(body, lg, tid, at, rosters, open_m)
        if keep:
            roster_proof.remember(body, league, espn_tid, at, not roster.quarantine)
        rb.extend(roster)
    if failed:
        # A successful team can report a transfer in this very pass. Resolve
        # all fresh identities before considering a failed team's old ones.
        fresh = {r.player_id for r in rb.records if r.KIND == "player"}
        as_of = now_utc()
        for tid in failed:
            _stored_roster(con, tid, open_m, rosters, fresh, as_of)
    res_r = store.put_many(con, rb.records)
    store.quarantine_many(con, rb.quarantine, league, now_utc())
    out["espn_rosters"] = {"teams": len(team_ids), **{k: res_r[k] for k in ("inserted", "duplicate", "revision")}}
    if trim and res["inserted"] == 0 and res["revision"] == 0:
        all_events = list(prev.values())
    else:
        all_events = list(_stored_events(con, league).values())
    if fast and not failed:
        # Marked with the store as it is after this build's own writes, so the next run with the same pages hits.
        post_rid = _espn_max_rid(con, league)
        if post_rid is not None and all(tid in roster_marks for tid in team_ids):
            sig = _resolver_sig(league, today, keep, post_rid, raw_teams, board_marks, roster_marks)
            roster_entries = {}
            # Extract directly from rosters.by_team via rb.records players (preserves exact names)
            pnames = {rec.player_id: rec.name for rec in rb.records if rec.KIND == "player" and getattr(rec, "name", None)}
            for tid_k, by_key in rosters.by_team.items():
                entries = []
                for pids in by_key.values():
                    for pid in sorted(pids):
                        if pid in pnames:
                            entries.append([pid, pnames[pid]])
                if entries:
                    roster_entries[tid_k] = entries
            _resolver_cache_save(league, sig, all_events, roster_entries, len(team_ids))
    return adapters.Resolver(league, teams, all_events, rosters)


def _roster_keep_on():
    return os.environ.get("SPORTS_AUDIT1215_ROSTER", "0").strip().lower() in ("1", "true", "yes", "on")


def _stored_roster(con, team_id, open_m, rosters, fresh, as_of):
    """Require a recent complete response and a matching canonical membership."""
    from . import roster_proof
    at, ids = roster_proof.read(team_id, as_of)
    for pid in ids:
        m = open_m.get(pid)
        if not m or m.team_id != team_id or pid in fresh or m.valid_from > at:
            continue
        if not all(t and t <= at for t in (m.observed_at, m.known_at)):
            continue
        p = store.latest(con, "player", "canonical", pid, as_of=at)
        if p is not None and p.observed_at and p.observed_at <= at and getattr(p, "name", None):
            rosters.add(team_id, pid, p.name)


def _latest_memberships(con, league):
    # ESPN roster memberships only: the history job's dated one-game rows (source espn_gamelog, one per player per
    # game) are closed intervals the resolver never uses and were decoded every cycle (bug sweep 2026-11-06 #44)
    rows = con.execute("SELECT r.* FROM records r JOIN (SELECT source, source_key, MAX(revision) rv FROM records "
                       "WHERE late = 0 AND kind='membership' AND source = 'espn' AND player_id LIKE ? "
                       "GROUP BY source, source_key) z ON "
                       "r.source = z.source AND r.source_key = z.source_key AND r.revision = z.rv "
                       "WHERE r.kind='membership'", (f"{league}:%",)).fetchall()
    return [(r["record_id"], store._rec(r)) for r in rows]


# an offer identity not seen for this long is cold - the same boundary sports/archive.py uses to move it out of the hot
# table (SPORTS_ARCHIVE_AFTER_H) - and is no longer a withdrawal candidate of a board read
REMOVAL_WINDOW_H = float(os.environ.get("SPORTS_ARCHIVE_AFTER_H", "72"))


def _board_offers(con, league, platform_prefix, observed_at, seen=()):
    """Current revision of every offer of this platform whose identity was SEEN (last_seen_at / observed_at /
    known_at) within REMOVAL_WINDOW_H - the offers a board read can still withdraw. Through store._latest_rows, so the
    store's own definition of "current" applies (and any later refinement of it). For every offer seen in the window
    it returns exactly the rows of the former league-wide scan, whatever their event (missing from the store,
    unresolved, started - the caller's per-offer checks are unchanged), so withdrawal semantics are kept; only offers
    unseen for longer (cold, as sports/archive.py defines it) are left out. The window applies to the whole identity
    (its latest sighting over all its rows), so the result does not depend on which revision a re-sighting touched.
    `seen`: offer ids the read just listed; they are passed over without decoding their payload (feeds-1223: PrizePicks'
    14,293 NBA offers were each decoded a second time here while the answer itself was still in memory).
    Filtered in SQL: no payload of another platform or of cold history is decoded (measured 2026-10-24: the
    league-wide scan decoded every offer of the league on every board read and drove the ingest child from ~120 to
    ~250 MB)."""
    since = (parse_utc(observed_at) - timedelta(hours=REMOVAL_WINDOW_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # store-slow 2026-11-09: the former query filtered substr(platform, 1, n) = prefix, which no index can serve, so
    # SQLite walked every offer revision of EVERY league and platform and read its table row (payload pages) twice per
    # ingest cycle - a cost that grew with the hot table, not with the venue. An offer's identity source IS its
    # platform (OfferSnapshot.identity) and every caller passes a whole platform name (prizepicks / underdog / kalshi;
    # no other platform starts with one of them), so source = ? selects exactly the same rows, through the covering
    # index records_offer_seen (store migration 8): index entries of this venue + league only, then the current rows.
    # Same rows, same order, same withdrawal semantics (test_store_slow_1109 compares both queries row for row).
    # The Python filter alone still fetched and sorted every listed payload.
    # Subtract this board's IDs once inside the covering index scan, before
    # selecting the current revisions. Keep the same single-statement read.
    # Only text IDs may enter NOT IN (one SQL NULL could mask a withdrawal).
    ids = None
    if (isinstance(seen, (set, frozenset)) and 0 < len(seen) <= 32768
            and os.environ.get("SPORTS_WITHDRAWAL_KEYS_1228", "1") == "1"
            and all(type(k) is str and len(k) <= 256 and "\x00" not in k for k in seen)
            and sum(map(len, seen)) <= 1024 * 1024):
        ids = json.dumps(list(seen), separators=(",", ":"))

    def current_rows(keys):
        # Uncorrelated LIST SUBQUERY. A per-identity json_each scan would be quadratic.
        skip = " AND source_key NOT IN (SELECT value FROM json_each(?))" if keys else ""
        args = (platform_prefix, league, platform_prefix, league, since)
        return con.execute(
            "SELECT r.* FROM (SELECT rid, MAX(revision) AS rv FROM records WHERE kind = 'offer' AND source = ? AND "
            f"league = ? AND {store.CURRENT_SQL} AND source_key IN (SELECT source_key FROM records WHERE kind = 'offer' AND "
            f"source = ? AND league = ? GROUP BY source_key HAVING MAX({store.SEEN_SQL}) >= ?{skip}) GROUP BY source_key) z "
            "CROSS JOIN records r WHERE r.rid = z.rid ORDER BY r.known_at DESC, r.source, r.source_key",
            args + ((keys,) if keys else ()))

    try:
        rows = current_rows(ids)
    except sqlite3.OperationalError as exc:
        if not ids or str(exc).lower() not in ("no such table: json_each", "no such function: json_each",
                                              "no such module: json_each"):
            raise
        rows = current_rows(None)
    return [(r["record_id"], store._rec(r)) for r in rows if r["source_key"] not in seen]


def _one_tx_on():
    """SPORTS_OFFERS_ONE_TX_1223 (join-1223, default on; 0 = a read's withdrawals in a second transaction, as before)."""
    return os.environ.get("SPORTS_OFFERS_ONE_TX_1223", "1").strip().lower() not in ("0", "false", "no", "off")


def _owns_ingest_write(con, league, *, standalone_books=False):
    # The standalone books command always visits one league at a time.
    return (league in ("nba", "nfl") and (standalone_books or CONCURRENCY <= 1) and _isolate_on()
            and os.environ.get("SPORTS_INGEST_BUSY_1229", "1") == "1"
            and isinstance(con, sqlite3.Connection) and not con.in_transaction)


def _ingest_failure(con, owned, exc):
    # An interrupted implicit transaction pins the next source's SELECT.
    # Another writer committing then breaks every write, including Jobs.
    # Only roll back this source's uncommitted work, never a caller's.
    detail = {}
    if owned:
        with store._WRITE_LOCK:
            if con.in_transaction:
                con.rollback()
                detail["sqlite_rolled_back"] = 1
    if isinstance(exc, sqlite3.Error) and getattr(exc, "sqlite_errorname", None):
        detail["sqlite_errorname"] = exc.sqlite_errorname
        if getattr(exc, "ingest_stage", None) in ("records", "quarantine"):
            detail["sqlite_stage"] = exc.ingest_stage
    return detail


def _capture_write(con, league, report, save, *args, **kw):
    """One nonblocking retry of an unchanged database batch, never a feed read."""
    if report is None or not _owns_ingest_write(con, league):
        return save(con, *args, **kw)
    stage = "quarantine" if save is store.quarantine_many else "records"

    def attempt():
        try:
            return save(con, *args, **kw)
        except sqlite3.Error as exc:
            exc.ingest_stage = stage
            raise

    if report.get("sqlite_busy_recovered"):
        return attempt()
    with store._WRITE_LOCK:
        before = con.total_changes
        try:
            return attempt()
        except sqlite3.OperationalError as exc:
            # A quarantine write can implicitly BEGIN even on SQLITE_BUSY.
            # Never repeat a batch that wrote anything, including sightings.
            if ((getattr(exc, "sqlite_errorcode", 0) or 0) & 255 != sqlite3.SQLITE_BUSY
                    or con.total_changes != before):
                raise
            if con.in_transaction:
                con.rollback()
        # The original attempt already had the full SQLite wait allowance.
        timeout = con.execute("PRAGMA busy_timeout").fetchone()[0]
        con.execute("PRAGMA busy_timeout=0")
        try:
            result = attempt()
            report.update(sqlite_busy_recovered=1, sqlite_stage=stage)
            return result
        finally:
            con.execute(f"PRAGMA busy_timeout={int(timeout)}")


def _store_offers(con, platform_prefix, league, batch, observed_at, read_ok):
    """Store a board read; offers seen before, still in the future and missing from a SUCCESSFUL read get a 'removed'
    revision (never on a failed read). Both in one transaction (_one_tx_on): a board build that reads the store in between
    would show the new lines beside those the same read withdrew."""
    retry = {} if platform_prefix in ("prizepicks", "underdog") else None

    def write(save, *args, **kw):
        return _capture_write(con, league, retry, save, *args, **kw)

    one = read_ok and _one_tx_on()
    res = None if one else write(store.put_many, batch.records)
    if not one:
        write(store.quarantine_many, batch.quarantine, league, observed_at)
    removed = 0
    if read_ok:
        seen = {r.offer_id for r in batch.records}
        stale = []
        for _, o in _board_offers(con, league, platform_prefix, observed_at, seen):
            if not o.platform.startswith(platform_prefix) or o.offer_id in seen or o.availability == "removed":
                continue
            if o.listed_start_utc and o.listed_time_kind == "start" and o.listed_start_utc <= observed_at:
                continue                                 # started: it left the board because the game began
            stale.append(store.withdrawn(o, observed_at))
        # what is withdrawn does not depend on the batch being stored: an offer of the batch is in `seen` either way
        if one:
            res = write(store.put_many, batch.records, then=stale)
            write(store.quarantine_many, batch.quarantine, league, observed_at)
            removed = res["then"]["revision"]
        else:
            removed = write(store.put_many, stale)["revision"]
    return {k: res[k] for k in ("inserted", "duplicate", "revision", "invalid")} | {
        **(retry or {}),
        "quarantined": len(batch.quarantine), "removed": removed,
        "quarantine_reasons": {f"{s}:{r}": n for (s, r), n in batch.reason_counts().items()}}


def _pp_guard_on():
    return os.environ.get("SPORTS_AUDIT1215_PP_COMPLETE", "0").strip().lower() in ("1", "true", "yes", "on")


def _pp_read_complete(body, batch=None):
    """audit-1215 #20 (SPORTS_AUDIT1215_PP_COMPLETE, default off -> always True, as before): a PrizePicks answer that
    is partial or missing player/line data still stores its valid offers but withdraws nothing. An unmarked full
    1,000-row page (lines._fetch_pp) is ambiguous; a well-formed empty board remains authoritative."""
    if not _pp_guard_on():
        return True
    if not isinstance(body, dict) or body.get("errors") or not isinstance(body.get("data"), list):
        return False
    data = body["data"]
    if batch is not None and any(q["reason"] == "missing_line_player_or_start" for q in batch.quarantine):
        return False
    links, meta = body.get("links", {}), body.get("meta", {})
    if not isinstance(links, dict) or any(links.get(k) for k in ("prev", "previous", "next")):
        return False
    if not isinstance(meta, dict):
        return False
    # Duplicated pages can fill total_count without covering that many identities.
    ids = {str(p["id"]) for p in data if isinstance(p, dict) and p.get("id")}
    if len(ids) != len(data):
        return False
    bounded = len(data) < 1000
    for page in (meta, meta.get("pagination", {}), body.get("pagination", {})):
        if not isinstance(page, dict) or page.get("has_more") or page.get("next_page"):
            return False
        if page.get("total_pages") not in (None, 1) or page.get("current_page") not in (None, 1):
            return False
        if page.get("total_count") is not None and page["total_count"] != len(data):
            return False
        if page.get("total_count") == len(data) or page.get("total_pages") == 1:
            bounded = True
    return bounded


def _ud_shape(body):
    """A successful HTTP response without the actual slate is not a withdrawal."""
    if not isinstance(body, dict):
        return False
    for field in ("over_under_lines", "players", "appearances", "games", "solo_games"):
        entries = body.get(field, [] if field == "solo_games" else None)
        if not isinstance(entries, list):
            return False
        if any(not isinstance(r, dict) or not isinstance(r.get("id"), (int, str)) or not str(r["id"]).strip()
               for r in entries):
            return False
    return True


def _ud_read_complete(body, batch):
    """Save individually valid lines, but expire absent ones only on a complete board."""
    if not _ud_shape(body) or any(q["reason"] == "missing_line_player_or_start" for q in batch.quarantine):
        return False
    for field in ("over_under_lines", "players", "appearances", "games", "solo_games"):
        rows = body.get(field, [])
        if len({str(row["id"]) for row in rows}) != len(rows):
            return False
    for page in (body, body.get("meta", {}), body.get("pagination", {})):
        if not isinstance(page, dict) or any(page.get(k) for k in (
                "has_more", "partial", "truncated", "next_page", "errors", "error")):
            return False
        if page.get("total_pages") not in (None, 1) or page.get("current_page") not in (None, 1):
            return False
        if page.get("total_count") not in (None, len(body["over_under_lines"])):
            return False
    links = body.get("links", {})
    return isinstance(links, dict) and not any(links.get(k) for k in ("next", "previous", "prev"))


def _save_player_batch(con, lg, resolver, read):
    """A partial observation only. Never infer withdrawals, mark series complete or claim an empty price read."""
    from . import kalshi_cycle, kalshi_window
    batch = kalshi_window.resolved(read, lg, resolver, time.time())
    received = read["received"]
    result = _store_offers(con, "kalshi", lg["key"], batch, received, False)
    result["repriced"] = 0 if result.get("invalid") else kalshi_window.tradable(batch)
    if result["repriced"]:
        kalshi_cycle.priced(lg["key"], parse_utc(received).timestamp())
    return result


# feeds-1223. ingest-nba reads PrizePicks, Underdog, the injury report, Polymarket and ESPN's games in one 320 MB child. PrizePicks' NBA
# list grew from 8,410 to 14,293 offers on December 23 (peak 294.7 MB RSS; virtual size runs ~60 MB above that, see vm_cap_mb), and its
# answer and records were still held while Underdog's loaded. Only HttpError / ValueError were caught per source, so anything else ended the
# league's whole pass: from 13:47Z to 16:47Z no Underdog, Polymarket or DraftKings read for the NBA, and Jobs.run started the pass
# again up to 3 times, asking PrizePicks again each time. Now each source's memory is given back before the next one starts and one
# source's failure is written down (OUTCOMES, on admin/ops) and leaves the others alone. SPORTS_INGEST_ISOLATE=0: as before.
OUTCOMES = "ingest_sources.json"


def _isolate_on():
    return os.environ.get("SPORTS_INGEST_ISOLATE", "1").strip().lower() not in ("0", "false", "off", "no")


def _give_back():
    """Between two sources: what the last one held is free before the next one's answer arrives (glibc; no-op elsewhere)."""
    if not _isolate_on():
        return
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def _source(out, name, step, *, con=None):
    """out[name] = step(). A failed source is that source's own entry; a stopped or switched-off collection still ends the pass."""
    owned = _owns_ingest_write(con, out.get("league"))
    try:
        out[name] = step()
    except Exception as e:                              # noqa: BLE001 - recorded; the sources after it still run
        detail = _ingest_failure(con, owned, e)
        if isinstance(e, (BudgetExceeded, flags.FlagOff)):
            raise
        if isinstance(e, (net.HttpError, ValueError)):
            out[name] = {"ok": False, "error": str(e)[:200]}
        elif not _isolate_on():
            raise
        else:
            out[name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}", "unexpected": True}
        out[name].update(detail)
    _give_back()


def _write_outcomes(league, out):
    """The last pass of each league, source by source: counts and error words only. Small, replaced in place, never fatal."""
    if not _isolate_on():
        return
    try:
        path = config.DATA_DIR / OUTCOMES
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        keep = ("ok", "error", "unexpected", "inserted", "duplicate", "revision", "removed", "quarantined", "offers", "events",
                "sqlite_errorname", "sqlite_stage", "sqlite_rolled_back", "sqlite_busy_recovered")
        rows = {k: {x: v[x] for x in keep if x in v} for k, v in out.items() if isinstance(v, dict) and k != "games"}
        games = out.get("games")
        if isinstance(games, dict):
            rows["games"] = {"ok": games.get("ok", True), **({"error": str(games["error"])[:160]} if games.get("error") else {})}
        # Kalshi has its own job: a pass replaces the sources it read and keeps the others' last entry, each with its own time.
        old = {k: v for k, v in (doc.get(league) or {}).items() if isinstance(v, dict)} if isinstance(doc, dict) else {}
        doc = {**(doc if isinstance(doc, dict) else {}), league: {**old, **{k: dict(v, at=now_utc()) for k, v in rows.items()}}}
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, separators=(",", ":"), default=str), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as e:                              # noqa: BLE001 - a report never costs a read
        print(f"ingest outcome not saved: {type(e).__name__}", file=sys.stderr)


def _read_pp(con, lg, resolver):
    from . import board_images
    league = lg["key"]
    body = cache.fetch("lines:prizepicks", league, lines.REFRESH_S, lambda: lines._fetch_pp(lg), refresh=True)
    # Resolver and feed reads take time. Neither an offer nor a
    # withdrawal was known at run start. Date each successful read.
    received = now_utc()
    if _pp_guard_on() and (not isinstance(body, dict) or not isinstance(body.get("data"), list)):
        return {"ok": False, "error": "missing projections list", "removed": 0}
    batch = adapters.pp_offers(body, lg, received, resolver)
    complete = _pp_read_complete(body, batch)
    res = _store_offers(con, "prizepicks", league, batch, received, complete)
    board_images.remember(league, "prizepicks", body, batch)
    if _pp_guard_on():
        res["complete"] = complete
    return res


def _read_ud(con, lg, resolver):
    from . import board_images
    league = lg["key"]
    body = cache.fetch("lines:underdog", league, lines.REFRESH_S, lambda: lines._fetch_ud(lg), refresh=True)
    received = now_utc()
    guard = os.environ.get("SPORTS_UD_COMPLETE_1215", "0").strip().lower() in ("1", "true", "yes", "on")
    if guard and not _ud_shape(body):
        return {"ok": False, "error": "incomplete player or offer lists", "removed": 0}
    batch = adapters.ud_offers(body, lg, received, resolver)
    complete = not guard or _ud_read_complete(body, batch)
    res = _store_offers(con, "underdog", league, batch, received, complete)
    board_images.remember(league, "underdog", body, batch)
    if guard:
        res["complete"] = complete
    return res


def _read_injuries(con, lg):
    report = _espn_injuries_raw(lg)
    received = now_utc()
    ib = adapters.espn_injuries(report, lg, received)
    retry = {}
    res = _capture_write(con, lg["key"], retry, store.put_many, ib.records)
    _capture_write(con, lg["key"], retry, store.quarantine_many, ib.quarantine, lg["key"], received)
    return {k: res[k] for k in ("inserted", "duplicate", "revision", "invalid")} | retry


def _store_stream(con, lg, resolver):
    """kalshi-live-1230. SPORTS_KALSHI_FEED_GRADES=1 only (the owner's switch, off): Kalshi's streamed prices enter the offers store instead of
    this pass's REST reads. They then count in NBA and NFL letters, more of them and younger than today's. Each price keeps the minute it
    arrived in, rounded down; a partial observation, so nothing is withdrawn by it. None = the stream has nothing now: REST as before."""
    from price_contracts import kalshi_contract

    from . import kalshi_cycle, kalshi_feed
    series_list = kalshi.SERIES.get(lg["key"])
    if not series_list or not kalshi_feed.grades_on():
        return None
    state, rows = kalshi_feed.read((lg["key"],))
    if state != "live" or not rows:
        return None
    minutes, out, progress = {}, {}, {}
    for m in rows:
        if m.get("sub_title") and m["series"] in series_list and kalshi_contract.read(m, m["series"], m["seen"])[0]:
            minutes.setdefault(int(m["seen"] // 60) * 60, []).append(m)
    for at in sorted(minutes):
        received = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        batch = adapters.Batch()
        for ev in kalshi_feed.events(minutes[at]):
            one = adapters.kalshi_offers([ev], lg, received, series_list[ev["series_ticker"]], resolver)
            n = progress.get(ev["series_ticker"], (0, 0))[1]
            progress[ev["series_ticker"]] = at, n + len(one.records)
            batch.extend(one)
        for k, v in _store_offers(con, "kalshi", lg["key"], batch, received, False).items():
            if isinstance(v, int):
                out[k] = out.get(k, 0) + v
    if kalshi_cycle.enabled():
        kalshi_cycle.record(lg["key"], [(s, at, "ok", n) for s, (at, n) in progress.items()])
    return dict(out, streamed=True, series_checked=len(progress), series_total=len(series_list)) if minutes else None


def ingest_league(con, league, sources=SOURCES, *, prop_plan=None):
    _check_budget()
    lg = config.league(league)
    observed_at = now_utc()
    out = {"league": league, "observed_at": observed_at}
    resolver = build_resolver(con, lg, observed_at, out)
    if "pp" in sources:
        _source(out, "prizepicks", lambda: _read_pp(con, lg, resolver), con=con)
    if "ud" in sources:
        _source(out, "underdog", lambda: _read_ud(con, lg, resolver), con=con)
    streamed = _store_stream(con, lg, resolver) if tuple(sources) == ("kalshi",) else None
    if streamed:
        out["kalshi"] = streamed
    elif "kalshi" in sources and kalshi.SERIES.get(league):
        from . import kalshi_cycle, kalshi_window
        kb, failed, progress = adapters.Batch(), [], []
        fair=tuple(sources)==("kalshi",) and kalshi_cycle.enabled()
        series_list=kalshi.SERIES[league]
        known = kalshi_window.targets(league, time.time()) if fair and not prop_plan else {}
        work = kalshi_cycle.order(league, series_list) if fair else series_list.items()
        if known:
            # One extra recovery pass, strictly a partial observation. An empty
            # or denied batch must not cost 10 more calls or remove other rows.
            work = ()
            try:
                with kalshi_window.pace.player_turn():
                    fresh = kalshi_window.fresh(known)
                received = now_utc()
                for series, events in fresh.items():
                    kb.extend(adapters.kalshi_offers(events, lg, received, series_list[series], resolver))
            except (net.HttpError, ValueError):
                kb = adapters.Batch()
                failed.append("event recovery unavailable")
        work = list(work)
        shared = first_saved = None
        swap = False
        if fair and not known and prop_plan and kalshi_window.pace.player_window():
            # The serial worker reuses one response across both leagues. During a
            # one-shot recovery no additional series may run, even after errors.
            if prop_plan.get("recovery_only"):
                work = []
            # Keep the received time for both. Never rebuild an unavailable batch or count a guessed success.
            if "read" not in prop_plan and "error" not in prop_plan:
                work = work[:-1]
                swap = bool(work and prop_plan.get("first_series") == (league, work[0][0]))
            # None is the one shared batch. Only exchange the first two
            # existing turns. An early retry still has no series to exchange.
            work.insert(int(swap), (None, None))
        # svc-1220 (D8): per-league counts of why series were not read - held by the shared pace gate (no request sent,
        # not recorded as an attempt), the sweep stopped by a 429 / hold, and series never reached - so a league that
        # goes hours without a read can be explained from the ingest output. Counting only: no request, order or gate
        # changes.
        why = {"held": 0, "blocked_at": None, "not_reached": 0}
        for i, (series, market) in enumerate(work):
            if series is None:
                if "read" not in prop_plan and "error" not in prop_plan:
                    try:
                        tickers = kalshi_window.dispatch_tickers(prop_plan, resolver, time.time(), con=con)
                        prop_plan["read"] = kalshi_window.player_batch(tickers)
                    except (net.HttpError, ValueError) as e:
                        prop_plan["error"] = net.error_label(e)
                        prop_plan["blocked"] = getattr(e, "status", None) == 429 or getattr(e, "not_before", None) is not None
                if "error" in prop_plan:
                    failed.append("player batch: " + prop_plan["error"])
                    if prop_plan["blocked"]:
                        why.update(blocked_at="player_batch", not_reached=len(series_list) - i)
                        break
                else:
                    if swap and kb.records:
                        # Persist in receipt order if both reads quote the same
                        # player. A single series cannot withdraw other offers.
                        first_saved = _store_offers(con, "kalshi", league, kb, now_utc(), False)
                        kb = adapters.Batch()
                    shared = _save_player_batch(con, lg, resolver, prop_plan["read"])
                    if len(work) - 1 < len(series_list):
                        why["batch_replaced"] = len(series_list) - (len(work) - 1)
                continue
            attempted=time.time()
            try:
                with kalshi_window.pace.player_turn() if fair and not i and not prop_plan else nullcontext():
                    evs = cache.fetch("kalshi:events", series, kalshi.REFRESH_S, lambda s=series: kalshi._events(s),
                                      refresh=True)
            except (net.HttpError, ValueError) as e:
                failed.append(f"{series}: {e}")
                blocked=(getattr(e,"status",None)==429 or getattr(e,"not_before",None) is not None)
                if not getattr(e,"held",False):
                    progress.append((series,attempted,"limited" if blocked else "failed",0))
                else:
                    why["held"] += 1
                if fair and blocked:
                    why["blocked_at"], why["not_reached"] = series, len(work) - i - 1
                    if swap and i == 0:
                        prop_plan.update(error="discovery blocked", blocked=True)
                    break
                continue
            # The ESPN lookup and the shared gate can take time. Don't mark
            # a price available at worker start before the page was received.
            one=adapters.kalshi_offers(evs, lg, now_utc(), market, resolver)
            progress.append((series,attempted,"ok",len(one.records)))
            kb.extend(one)
        out["kalshi"] = _store_offers(con, "kalshi", league, kb, now_utc(),
                                       not known and not failed and not kb.quarantine and shared is None)
        if first_saved:
            summary = out["kalshi"]
            for field in ("inserted", "duplicate", "revision", "invalid", "quarantined"):
                summary[field] = summary.get(field, 0) + first_saved.get(field, 0)
            for reason, n in first_saved.get("quarantine_reasons", {}).items():
                counts = summary.setdefault("quarantine_reasons", {})
                counts[reason] = counts.get(reason, 0) + n
        if shared is not None:
            out["kalshi"]["window"] = shared
            out["kalshi"]["repriced"] = shared["repriced"]
        if known:
            usable = sum(r.availability == "open" and any(q.offered for q in r.sides) for r in kb.records)
            out["kalshi"]["repriced"] = usable if not out["kalshi"].get("invalid") else 0
        if fair:
            kalshi_cycle.record(league,progress)
            out["kalshi"]["series_checked"]=sum(v[2]=="ok" for v in progress)
            out["kalshi"]["series_total"]=len(series_list)
            out["kalshi"]["series_skipped"]=why                 # svc-1220 (D8): telemetry only
        if failed:
            out["kalshi"]["errors"] = failed[:5]
    if "injuries" in sources:
        _source(out, "injuries", lambda: _read_injuries(con, lg), con=con)
    if "oddsapi" in sources:                        # the one Odds API path (ledger; events / players resolved)
        from .books import sources as book_sources
        _source(out, "oddsapi", lambda: book_sources.oddsapi_ingest(con, league, observed_at, resolver, _espn_teams(lg)), con=con)
    if "polymarket" in sources:
        from .books import sources as book_sources
        _source(out, "polymarket", lambda: book_sources.polymarket_ingest(con, league, observed_at, resolver), con=con)
    if "books" in sources:
        _source(out, "books", lambda: _ingest_books(con, lg, resolver))
    if "games" in sources:
        from . import kalshi_window
        window = {}

        def at_game_slot():
            # Roster, injury and ESPN context work can outlast a provider hold.
            # Check eligibility at the already due games read, once. Only local
            # hints and the in-memory resolver here; canonical writes stay below.
            at = time.time()
            if kalshi_window.stalled(league, at):
                wanted = kalshi_window.listed(league, at, resolver)
                if wanted:
                    window["wanted"] = wanted
                    return window
            return None

        share = CONCURRENCY <= 1 and "espn" in sources and "kalshi" not in sources
        out["games"] = _ingest_games(lg, at_game_slot) if share else _ingest_games(lg)
        # The game lease, store and collection lock have all been released before touching the canonical store.
        if window and "read" in window:
            out["player_prices"] = _save_player_batch(con, lg, resolver, window["read"])
            # At most one more of the replaced game slots, and only after both primary reads succeeded.
            # Never spend a player retry or extend the worker deadline.
            try:
                from sports import supplemental_exchanges
                prices = out["games"].get(league, {}).get("kalshi", {})
                if prices.get("recovered_winner_rows") and prices["recovered_winner_rows"] == prices["matched"]:
                    # An extra game in unused space cannot create another request.
                    out["supplemental"] = {"state": "no_slot"}
                else:
                    out["supplemental"] = supplemental_exchanges.collect(
                        league, prices, out["player_prices"], parse_utc(observed_at).timestamp() + JOB_TIMEOUT_S - 30)
            except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                out["supplemental"] = {"state": "failed", "error": type(exc).__name__}
    _write_outcomes(league, out)
    return out


def _ingest_books(con, lg, resolver=None, resolver_for=None, tiers=None, probe=True, budget=None, until=None):
    """FanDuel / BetRivers / OddsPapi through the books worker; every successful game read also becomes sc-1 offers.
    resolver: built by the ingest cycle; resolver_for(league): the books job's lazy one (_BookResolvers). tiers /
    probe: books.worker.run_once (the books job reads the pair tier of every league first)."""
    from .books import bridge, store as book_store, worker as book_worker
    with _COLLECT_LOCK:
        owned = _owns_ingest_write(con, lg["key"], standalone_books=isinstance(resolver_for, _BookResolvers))
        bdb = book_store.connect()
        try:
            sink = bridge.sink(con, resolver_for or (lambda league: resolver))
            res = book_worker.run_once(bdb, (lg["key"],), sink=sink, tiers=tiers, probe=probe, budget=budget,
                                       until=until)
            res["sc1_offers"] = sink.totals
            return res
        except Exception as e:                          # noqa: BLE001 - one source never stops the cycle
            # books.db already recorded the read and its next due time.
            # Clean only this pass's failed canonical write before reuse.
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}", **_ingest_failure(con, owned, e)}
        finally:
            bdb.close()


def books_league(con, league, now=None, tiers=None, resolvers=None, probe=True, budget=None, until=None):
    """The books job for one league (scheduler "books"): exits at once - no provider request, no ESPN read, no canonical
    write - unless books.worker.pending says a game list, a game on the direct ladder or a probe is due. Otherwise
    books.worker.run_once with the sc-1 sink (only `tiers` when given); the canonical resolver (ESPN events / rosters
    through the shared caches) is built lazily, before the league's first provider read (_BookResolvers)."""
    from .books import store as book_store, worker as book_worker
    with _COLLECT_LOCK:
        bdb = book_store.connect()
        try:
            due = book_worker.pending(bdb, (league,), now=now)
        finally:
            bdb.close()
    if not due:
        return {"league": league, "due": False}
    _check_budget()                                     # store cap + DISK_FREE_FLOOR_MB, as every ingest cycle
    lg = config.league(league)
    observed_at = now_utc()
    out = {"league": league, "due": True, "observed_at": observed_at}
    resolvers = resolvers or _BookResolvers(con, observed_at)
    out["books"] = _ingest_books(con, lg, resolver_for=resolvers.bind(league, out), tiers=tiers, probe=probe,
                                 budget=budget, until=until)
    out["resolver_built"] = "espn_events" in out
    return out


class _BookResolvers:
    """resolver_for(league) for the books job's sinks (arbfresh-1130). The canonical resolver (ESPN events / rosters
    through the shared caches) is built on the league's first provider read - bridge.sink's prepare runs it BEFORE that
    read, so a failing build sends no book request (books.worker._prepare) - and a run that reads nothing (lease held,
    nothing but a game list or a probe due, providers cooling down) builds none. ONE league's resolver is held at a time:
    building another league's first releases it, so the two never sit in memory together (108 MB job cap). A failed
    build is not retried in the same run (ESPN down: one attempt per league per run, no book read)."""

    def __init__(self, con, observed_at):
        self.con, self.observed_at = con, observed_at
        self.league = self.resolver = None
        self.errors, self.outs, self.builds = {}, {}, []

    def bind(self, league, out):
        """The out dict that receives the league's espn_events / espn_rosters counts (the pass that builds it)."""
        self.outs[league] = out
        return self

    def __call__(self, league):
        if league in self.errors:
            raise self.errors[league]
        if self.league != league:
            self.league = self.resolver = None          # release the other league's resolver before building
            gc.collect()
            owned = _owns_ingest_write(self.con, league, standalone_books=True)
            prev_fast = getattr(_BOOKS_FAST_CTX, "active", False)
            _BOOKS_FAST_CTX.active = True
            try:
                r = build_resolver(self.con, config.league(league), self.observed_at,
                                   self.outs.setdefault(league, {}))
            except Exception as e:                      # noqa: BLE001 - re-raised; the league's reads are skipped
                # The books worker catches failed preflights inside run_once.
                # Do not leave its implicit transaction for the next league.
                detail = _ingest_failure(self.con, owned, e)
                if detail:
                    self.outs.setdefault(league, {})["resolver_write"] = detail
                self.errors[league] = e
                raise
            finally:
                _BOOKS_FAST_CTX.active = prev_fast
            self.league, self.resolver = league, r
            self.builds.append(league)
        return self.resolver


def cmd_books(a, con):
    """python -m sports.worker books nba nfl: FanDuel / BetRivers (+ OddsPapi when its guard allows) on the direct
    ladder (books/schedule.py), the scheduler's light "books" job. Exit 3 when ingestion is paused (store cap / disk
    floor), so the scheduler records a failure instead of a silent success.

    arbfresh-1130 review: two passes over the leagues - first the pair tier (FanDuel / BetRivers, the only arbitrage
    legs) of EVERY league, then the other books (Bovada / OddsPapi, the AU books) in reverse league order, so the last
    league's resolver is reused. Before, NBA's Bovada and Unibet AU reads all ran before NFL's first FanDuel read. The
    same games are read on the same ladder - only the order changes.

    booksfix-1210: the whole job runs on one wall-clock budget (books.worker.RUN_BUDGET_S, default 240 s; the scheduler
    kills it at 600 s). Each league x pass gets an even share of the time left (unused time rolls forward); a provider /
    league that runs out of time stops at a game boundary - everything read so far is already stored - and is listed in
    out["time"]["skipped"]; its games stay due for the next run (every minute). The job then exits 0."""
    from .books import worker as book_worker
    flags.require("SPORTS_INGEST")
    out = {}
    budget = book_worker.TimeBudget()
    resolvers = _BookResolvers(con, now_utc())
    leagues = list(a.leagues)
    if leagues and os.getenv("SPORTS_SUPPLEMENTAL_BOOKS") != "0" and os.getenv("SCOUT_RESEARCH_1220") != "0":
        try:                                        # books-turn-1223: the other leagues first, when they were left out for a while
            _check_budget()
            from .books import supplemental_leagues
            with _COLLECT_LOCK:
                early = supplemental_leagues.turn(budget)
            if early:
                out["supplemental_turn"] = early
        except Exception as exc:                    # noqa: BLE001 - never in the way of the ordinary passes (a full store stops them itself)
            out["supplemental_turn"] = {"state": "unavailable", "reason": type(exc).__name__}
    if os.environ.get("SPORTS_HARDROCK_RELAY") == "1":
        # Local, bounded transport import before any external book call. Keep its report separate
        # so an empty/failed relay cannot suppress the normal pair/other league passes.
        for lg, report in (("nfl", "hardrock_relay"), ("nba", "hardrock_relay_nba")):
            if lg not in leagues or budget.over():
                continue
            try:
                out[report] = books_league(con, lg, tiers=(-1,), resolvers=resolvers, probe=False,
                                           budget=budget, until=budget.share(1, 16))
            except Exception as e:
                out[report] = {"state": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    plan = [(phase, lg) for phase, order in (("pair", leagues), ("other", leagues[::-1])) for lg in order]
    for i, (phase, lg) in enumerate(plan):
        tiers = (book_worker.PAIR_TIER,) if phase == "pair" else book_worker.OTHER_TIERS
        prev = out.get(lg)
        if prev is not None and (prev.get("state") == "failed" or
                                 (not prev.get("due") and prev.get("state") != "skipped")):
            continue                                # paused / nothing due in the pair pass: not re-checked
        if budget.over():                           # no time left: not started (its games stay due)
            names = sorted(n for n, pv in book_worker.providers.PROVIDERS.items()
                           if book_worker._tier(n) in tiers and pv.configured()[0])
            for n in names:
                budget.skip(n, lg, "run time budget")
            r = {"league": lg, "state": "skipped", "reason": "run time budget", "providers": names}
            if prev is None:
                out[lg] = r
            else:
                prev["books_other"] = r
            continue
        try:
            r = books_league(con, lg, tiers=tiers, resolvers=resolvers, probe=phase == "other", budget=budget,
                             until=budget.share(1, len(plan) - i))
        except BudgetExceeded as e:
            r = {"state": "failed", "error": str(e)}
        except Exception as e:                      # noqa: BLE001 - one league never stops the other
            r = {"state": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
        if prev is None:
            out[lg] = r
        else:
            prev["books_other"] = r.get("books", r)
            prev["resolver_built"] = bool(prev.get("resolver_built") or r.get("resolver_built"))
            for k in ("espn_events", "espn_rosters"):
                if k in r and k not in prev:
                    prev[k] = r[k]
    from .books import extra_markets
    out["extra_markets"] = extra_markets.flush()         # all-props-1222: small files only, read back by /api/sports/books/lines
    # Only unused time after both regular passes. No new job, resolver or offer-store writes.
    if (leagues and not budget.over() and not budget.skipped and os.getenv("SPORTS_SUPPLEMENTAL_BOOKS") != "0"
            and os.getenv("SCOUT_RESEARCH_1220") != "0"):
        try:
            from .books import supplemental_leagues
            if supplemental_leagues.active(supplemental_leagues.successful_primary(out)):
                # A complete primary read already checked this job's store cap and disk floor.
                resolvers.resolver = None   # no more primary passes; release the roster before a league response
                gc.collect()
                with _COLLECT_LOCK:
                    out["supplemental_books"] = supplemental_leagues.tick(budget, out)
        except Exception as exc:
            out["supplemental_books"] = {"state": "unavailable", "reason": type(exc).__name__}
    out["quote_archive"] = _archive_books(budget)
    out["resolver_builds"] = resolvers.builds
    out["time"] = budget.report()
    out["rss_mb"] = rss_mb()
    _print(out)
    if a.leagues and all("ingestion paused" in str((out.get(lg) or {}).get("error") or "") for lg in a.leagues):
        raise SystemExit(3)
    return out


def _archive_books(budget):
    """storage-room-1222: a few seconds of moving finished games' prices into verified blocks (books/quote_archive.py), last in
    the books job and under its lease. It never fails the job, and it also runs while ingestion is paused, when space matters most."""
    from .books import quote_archive, store as book_store, worker as book_worker
    if not quote_archive.on() or budget.over():
        return {"state": "off" if not quote_archive.on() else "no time"}
    try:
        db = book_store.connect()
        try:
            if db.pg or not book_store.take_lease(db, book_worker.HOLDER, book_worker.LEASE_TTL_S):
                return {"state": "busy"}
            try:
                left = budget.left()
                return quote_archive.run(db, budget_s=quote_archive.SLICE_S if left is None else min(quote_archive.SLICE_S, left))
            finally:
                book_store.release_lease(db, book_worker.HOLDER)
        finally:
            db.close()
    except Exception as exc:                            # noqa: BLE001 - prices were already read and stored
        return {"state": "failed", "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def _ingest_games(lg, player_window=None):
    from .games import collect, store as game_store
    with _COLLECT_LOCK:
        gdb = game_store.connect()
        try:
            result = collect.tick(gdb, (lg["key"],), **({"player_window": player_window} if player_window else {}))
            if not result.get("busy"):
                from . import game_books
                result["game_books"] = game_books.refresh(gdb, lg["key"])
            return result
        except Exception as e:                          # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        finally:
            gdb.close()


# ------------------------------------------------------------------------------------------------------ settlement
def _settled_events(con, league):
    """event ids of this league that already hold at least one settlement record (one indexed scan)."""
    return {r[0] for r in con.execute("SELECT DISTINCT event_id FROM records WHERE kind='settlement' AND event_id LIKE ?",
                                      (f"{league}:%",))}


def _settled_among(con, league, event_ids):
    """The members of event_ids _settled_events returns: one seek per game, not a walk of every settlement row."""
    low = f"{league}:".lower()                          # LIKE ignores ASCII case
    return {x for x in event_ids if x.lower().startswith(low) and con.execute(
        "SELECT 1 FROM records WHERE kind='settlement' AND event_id=? LIMIT 1", (x,)).fetchone()}


def _events_with_offers(con, league, event_ids):
    from . import settle_run
    if settle_run.enabled():
        return {x for x in event_ids if settle_run.event_exists(con, x)}
    out = set()
    ids = sorted(event_ids)
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        out |= {r[0] for r in con.execute(f"SELECT DISTINCT event_id FROM records_meta_all WHERE kind='offer' AND "
                                          f"event_id IN ({','.join('?' * len(part))})", part)}
    return out


def _current_offer_revisions(con, idents, *, moved_from=None):
    """{(source, source_key): (record_id, event_id)} - each identity's CURRENT revision (store.CURRENT_SQL, the highest
    non-late revision) over hot + archive (records_meta_all: metadata only, no archive file is decoded).

    audit 2026-11-28 (sportsettle #1): store.offers(event_id=X) filters to event X BEFORE taking MAX(revision), so an
    identity whose newest revision moved to another game (reschedule, resolver correction, re-linked PP / UD id) still
    settled its old revision under X. The caller settles an offer under X only when this current revision is the one
    it read AND still names X.

    For movement checks the aggregate sees ALL games and NULLs for every key.
    A return to X or a subsequent unlink must beat an older move. The HAVING
    clause excludes unchanged keys only after choosing the latest revision.
    A nested IN can lose source-key pushdown on older SQLite releases.
    """
    from itertools import groupby

    out = {}
    where = f"kind='offer' AND source=? AND {store.CURRENT_SQL}"
    for source, pairs in groupby(sorted(set(idents)), key=lambda pair: pair[0]):
        keys = [key for _, key in pairs]
        for offset in range(0, len(keys), 256):
            part = keys[offset:offset + 256]
            lookup = ",".join("?" * len(part))
            args = [source, *part]
            query = ("SELECT source_key,record_id,event_id,MAX(revision) FROM records_meta_all_keys "
                     f"WHERE {where} AND source_key IN ({lookup}) GROUP BY source_key")
            if moved_from is not None:
                query += " HAVING SUM(event_id<>?)>0"
                args.append(moved_from)
            for key, rid, event_id, _ in con.execute(query, args):
                if rid is not None:
                    out[(source, key)] = (rid, event_id)
    return out


MOVED_EXAMPLES_MAX = 20


def current_revision_on(env=None):
    """SPORTS_SETTLE_CURRENT_REVISION (default ON since unpark-2 2026-12-20 - correctness, moved 0 of 0 when measured;
    =0 rolls back): each offer settles only under its CURRENT revision's game. Off, the moved offers are still counted
    (settle_league 'moved' / admin ops settle_stages).
    Not settled by this flip: PrizePicks says picks may be DNPd when a game is postponed to a new day, so a reschedule
    may be a void rather than a regrade under the new game - the 'moved' count shows how many offers that touches."""
    env = os.environ if env is None else env
    return env.get("SPORTS_SETTLE_CURRENT_REVISION", "").strip().lower() not in ("0", "false", "no", "off")


def _moved_offers(con, e, cand, out, raise_errors=False, run=None):
    """Record ids among cand (offers read under event e) whose identity's CURRENT revision is another record naming
    another game. Counts them into out['moved'] with up to MOVED_EXAMPLES_MAX {platform, offer_id, old_event,
    new_event} examples. A failed check is a diagnostic gap (out['moved_error']), never a settlement failure -
    unless raise_errors (the skip is on and depends on it)."""
    t1 = time.time()
    moved = set()
    try:
        idents = [o.identity() for _, o in cand]
        if run is not None:                             # leaves out only identities proven to be this game's own row
            idents = run.maybe_moved(e.event_id, idents)
        cur = _current_offer_revisions(con, idents, moved_from=e.event_id)
        for rid, o in cand:
            c = cur.get(o.identity())
            if c is not None and c[0] != rid and c[1] is not None and c[1] != e.event_id:
                moved.add(rid)
                out["moved"] += 1
                if len(out["moved_examples"]) < MOVED_EXAMPLES_MAX:
                    out["moved_examples"].append({"platform": o.platform, "offer_id": o.offer_id,
                                                  "old_event": e.event_id, "new_event": c[1]})
    except Exception as ex:                             # noqa: BLE001
        if raise_errors:
            raise
        out["moved_error"] = f"{type(ex).__name__}: {str(ex)[:200]}"
        moved = set()
    out["moved_check_s"] += time.time() - t1
    return moved


def settles_here(o):
    """True when settle_league settles this stored offer: a resolved player's pick'em / Kalshi / Polymarket offer. A
    sportsbook price is a market reference, never a settled offer: every relayed book ("oddsapi:" / "oddspapi:") and every
    direct book feed (books/bridge.DIRECT - FanDuel, BetRivers, Bovada, Unibet AU, PointsBet AU, Hard Rock Bet).
    books-on-1209: Bovada was missing from the old hand-written list, so its quotes were settled under "book house rules
    (unverified)"; reading bridge.DIRECT keeps every direct book (and the next one added there) out."""
    return o.player_id is not None and _settle_source(o.platform)


def _settle_source(platform):
    from .books.bridge import DIRECT
    return not (platform.startswith(("oddsapi", "oddspapi")) or platform in DIRECT)


def _compact_settle():
    return os.environ.get("SPORTS_SETTLE_COMPACT_1213", "1").strip().lower() in ("1", "true", "on", "yes")


def _settle_candidates(con, event_id, limit=100000, run=None):
    if _compact_settle():
        rows = store.scoped_offer_payloads(con, event_id, _settle_source, limit, run)
    else:
        rows = store.offers(con, event_id=event_id, limit=limit)
    return [(rid, o) for rid, o in rows if settles_here(o)]


def _recent_unsettled(con, events, now):
    """Cheap probe after an hourly pass. No four-day offer scan or bulk settlement history read."""
    end = parse_utc(now)
    candidates = []
    for e in events:
        if e.status not in ("final", "scheduled", "in_progress"):
            continue
        try:
            age = (end - parse_utc(e.start_utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            continue
        if not 0 <= age <= 8 * 3600 or (age < 3600 and e.status != "final"):
            continue
        if con.execute("SELECT 1 FROM records WHERE kind='settlement' AND event_id=? LIMIT 1",
                       (e.event_id,)).fetchone():
            continue
        if con.execute("SELECT 1 FROM records_meta_all WHERE kind='offer' AND event_id=? LIMIT 1",
                       (e.event_id,)).fetchone():
            candidates.append(e)
    # Put known finals first. Rotate each group if more than six games are in
    # progress, so an incomplete feed at the front cannot occupy all passes.
    ordered = []
    for final in (True, False):
        group = sorted((e for e in candidates if (e.status == "final") == final),
                       key=lambda e: (e.start_utc, e.event_id))
        if group:
            offset = (int(end.timestamp() // 900) * 6) % len(group) if len(group) > 6 else 0
            ordered.extend(group[offset:] + group[:offset])
    return ordered[:6], len(candidates)


def settle_league(con, league, ctx=None, now=None, since=None, max_catchup=None, *, quick_finals=False):
    """Settle the stored offers of this league's started games. Every game started in the last SETTLE_LOOKBACK_DAYS is
    re-read (ESPN corrects box scores). CATCH-UP (fresh 2026-10-24): an older game since SETTLE_FLOOR (or `since`)
    that has offers but NO settlement yet - a missed / failed / killed cycle - is settled too, at most max_catchup per
    run (oldest first), so a gap heals itself without re-reading every old game every hour. Idempotent: settlement.record
    stores an unchanged result once."""
    from . import espn, settle_run
    t_setup = time.monotonic()
    lg = config.league(league)
    now = now or now_utc()
    done = set((ctx.cursor or {}).get("done", [])) if ctx else set()
    recent = (parse_utc(now) - timedelta(days=SETTLE_LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    floor = since or SETTLE_FLOOR
    stored = [e for e in _stored_events(con, league).values()
              if e.start_utc and e.start_utc < now and e.event_id not in done and e.status not in ("cancelled",)]
    if quick_finals:
        evs, total = _recent_unsettled(con, stored, now)
        old = []
    else:
        evs = [e for e in stored if e.start_utc >= recent]
        old = [e for e in stored if floor <= e.start_utc < recent]
    if old:
        have = (_settled_among(con, league, {e.event_id for e in old}) if settle_run.enabled()
                else _settled_events(con, league))
        with_offers = _events_with_offers(con, league, {e.event_id for e in old} - have)
        old = sorted((e for e in old if e.event_id in with_offers), key=lambda x: x.start_utc)
        evs += old[:max_catchup if max_catchup is not None else SETTLE_CATCHUP_MAX]
    out = {"events": 0, "observations": {}, "settlements": {"inserted": 0, "unchanged": 0, "revision": 0, "kept": 0},
           "empty_box": 0, "moved": 0, "moved_skipped": 0, "moved_examples": [], "moved_check_s": 0.0,
           "settle_io": {"compact": _compact_settle(), "offers": 0, "sides": 0, "read_s": 0.0, "write_s": 0.0}}
    from . import settle_archive_reuse
    archive_reads = settle_archive_reuse.Pass(out["settle_io"]["compact"] and not quick_finals)
    if quick_finals:
        deadline = time.monotonic() + 75.0
        out["recent"] = {"candidates": total, "checked": 0, "finals": 0}
    out["fresh_events"] = []
    fresh_since = (parse_utc(now) - timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    evs = evs if quick_finals else sorted(evs, key=lambda x: x.start_utc)
    io = out["settle_io"]
    run = None                                          # quick_finals reads at most six games: one walk costs more
    if io["compact"] and not quick_finals and settle_run.enabled():
        run = settle_run.Run(con, [e.event_id for e in evs], _settle_source)
    io.update(games=len(evs), setup_s=round(time.monotonic() - t_setup, 2), espn_s=0.0, box_s=0.0)
    for e in evs:
        if quick_finals:
            if time.monotonic() >= deadline:
                out["recent"]["budget_stopped"] = True
                break
            out["recent"]["checked"] += 1
        espn_id = e.event_id.split(":")[-1]
        t_espn = time.monotonic()
        try:                                    # re-read within the lookback: ESPN corrects final box scores
            summ, raw = espn.summary_and_raw(lg, espn_id, refresh=quick_finals or e.status == "final")
        except (net.HttpError, ValueError):            # audit-1215 #15: an unreadable 200 leaves this game unresolved
            continue
        finally:
            io["espn_s"] = round(io["espn_s"] + time.monotonic() - t_espn, 2)
        if quick_finals and summ.get("completed") is not True:
            continue
        t_box = time.monotonic()
        if raw is not None and summ.get("completed"):
            _game_store_final(lg, espn_id, raw)         # the game store's box score + play-by-play: same request
        observed_at = now_utc()
        if summ.get("completed") and e.status != "final":
            e = replace(e, status="final", observed_at=observed_at, known_at=observed_at)
            store.put(con, e)
        b = adapters.espn_box(summ, lg, e.event_id, observed_at)
        res = store.put_many(con, b.records)
        store.quarantine_many(con, b.quarantine, league, observed_at)
        for k in ("inserted", "duplicate", "revision"):
            out["observations"][k] = out["observations"].get(k, 0) + res[k]
        io["box_s"] = round(io["box_s"] + time.monotonic() - t_box, 2)
        if e.status == "final":
            obs, obs_entered = {}, None
            for r in b.records:
                if r.KIND == "stat":
                    obs.setdefault(r.participant_id, {})[r.stat] = r
            if any(r.get("entered") for rows in (summ.get("players") or {}).values() for r in rows):
                obs_entered = {}                        # a 0-minute appearance read as played (settlement.ENTERED_RULE)
                for r in adapters.espn_box(summ, lg, e.event_id, observed_at, settle=True).records:
                    if r.KIND == "stat":
                        obs_entered.setdefault(r.participant_id, {})[r.stat] = r
            if not obs:                                 # completed but no box score yet / a partial ESPN answer: a
                out["empty_box"] += 1                   # transient gap - settle on a later read, never 'unresolved'
                out["events"] += 1                      # for every player (and the game is not marked done)
                continue
            # players whose read changes only through the entered rule (did_not_play in the stored read, played here)
            entered = {pid for pid, d in (obs_entered or {}).items()
                       if any(r.participation == "played" for r in d.values())
                       and not any(r.participation == "played" for r in obs.get(pid, {}).values())}
            sts = []
            t_read = time.monotonic()
            with archive_reads.reading():
                cand = (_settle_candidates(con, e.event_id, run=run) if run is not None
                        else _settle_candidates(con, e.event_id))
            io["offers"] += len(cand)
            io["read_s"] += round(time.monotonic() - t_read, 4)
            # book prices are market references, never settled offers (settles_here)
            skip_moved = current_revision_on()
            moved = _moved_offers(con, e, cand, out, raise_errors=skip_moved, run=run)
            for rid, o in cand:
                if skip_moved and rid in moved:         # its current revision is another game's offer: that game
                    out["moved_skipped"] += 1           # settles it (its old revision never does)
                    continue
                if o.player_id in entered and settlement.entered_plays(o.platform):
                    sts += settlement.settle_offer(o, obs_entered.get(o.player_id, {}), e, observed_at,
                                                   rule_suffix=settlement.ENTERED_RULE[o.platform.split(":")[0]])
                else:
                    sts += settlement.settle_offer(o, obs.get(o.player_id, {}), e, observed_at)
            t_write = time.monotonic()
            c = settlement.record_bounded(con, sts) if io["compact"] else settlement.record(con, sts)
            io["sides"] += len(sts)
            io["write_s"] += round(time.monotonic() - t_write, 4)
            for k, v in c.items():
                out["settlements"][k] = out["settlements"].get(k, 0) + v
            if summ.get("completed") is True and e.start_utc >= fresh_since:
                if quick_finals:
                    out["recent"]["finals"] += 1
                out["fresh_events"].append(e.event_id)
            done.add(e.event_id)
            if ctx:
                ctx.checkpoint({"done": sorted(done)})
        out["events"] += 1
    io["archive"] = archive_reads.stats()
    io["recorded"] = dict(out["settlements"])           # admin ops: how much of a run was new work
    if run is not None:
        io["selection"] = dict(run.stats)
    out["moved_check_s"] = round(out["moved_check_s"], 2)
    if out["moved"]:
        print(f"[settle] {league}: {out['moved']} offer(s) read under a game whose CURRENT revision names another game"
              f" ({'skipped' if current_revision_on() else 'still settled here'}, SPORTS_SETTLE_CURRENT_REVISION="
              f"{'1' if current_revision_on() else '0'}); first: {json.dumps(out['moved_examples'][:5])}", flush=True)
    return out


def _stored_early(gdb, lg, espn_id, raw):
    """The stored final cannot be read as a finished box and this body can."""
    from . import listed_newest
    if not listed_newest.grades_on():
        return False
    game = gdb.one("SELECT box_source, ended_at, state FROM sports_game_games WHERE league = ? AND event_id = ?", (lg["key"], espn_id))
    comp = ((raw.get("header") or {}).get("competitions") or [{}])[0]
    ended = (raw.get("meta") or {}).get("lastPlayWallClock")
    return bool(game) and comp.get("boxscoreSource") == "full" and bool(ended) and not (
        game["box_source"] == "full" and game["ended_at"] and game["state"] == "post")


def _game_store_final(lg, espn_id, raw):
    """Store a final game in sports/games from the settlement's own ESPN body (first read only; never breaks
    settlement). NFL play roles need one extra core-plays request per game - unique data, fetched once.
    SCOUT_LISTED_NEWEST_GRADES_1231=1 (off): a game stored before its box was whole is stored again from the first whole body.
    listed_research leaves such a game out, so without this it stays out of every list row for good."""
    try:
        from .games import collect, store as game_store
        gdb = game_store.connect()
        try:
            if not game_store.has_game(gdb, lg["key"], espn_id) or _stored_early(gdb, lg, espn_id, raw):
                collect.ingest_body(gdb, lg, espn_id, raw)
        finally:
            gdb.close()
    except Exception:                                   # noqa: BLE001
        traceback.print_exc()


# ------------------------------------------------------------------------------------------------------------- CLI
def _print(x):
    print(json.dumps(x, indent=1, default=str), flush=True)


def cmd_ingest(a, con):
    flags.require("SPORTS_INGEST")
    jobs = Jobs(con)
    srcs = tuple(s.strip() for s in a.sources.split(",")) if a.sources else SOURCES
    results = {}
    from . import kalshi_cycle
    fair=srcs==("kalshi",) and kalshi_cycle.enabled()
    started=time.time()
    ordering=kalshi_cycle.leagues(a.leagues) if fair else a.leagues
    plan = None
    with ThreadPoolExecutor(max_workers=max(1, CONCURRENCY)) as ex:
        if CONCURRENCY <= 1:
            # audit-1215 #34: one league at a time, and nothing runs beside a timed-out league's thread (still writing
            # on this connection) - the rest are not_run and main() ends the process, as cmd_settle does
            ordering = list(ordering)
            from . import kalshi_window
            plan = kalshi_window.scheduled(ordering, started) if fair else None
            kwargs = {"prop_plan": plan} if plan else {}
            for i, lg in enumerate(ordering):
                if plan and plan.get("recovery_only") and not plan["wanted"]:
                    results[lg] = {"state": "not_run", "error": plan["error"]}
                    continue
                results[lg] = ex.submit(jobs.run, f"ingest:{lg}:{','.join(srcs)}:{bucket(a.bucket_min)}", "ingest",
                                        lambda ctx, lg=lg: ingest_league(con, lg, srcs, **kwargs)).result()
                if results[lg].get("still_running"):
                    for rest in ordering[i + 1:]:
                        results[rest] = {"state": "not_run", "error": f"{lg} ingest still running after its timeout"}
                    break
        else:
            futs = {lg: ex.submit(jobs.run, f"ingest:{lg}:{','.join(srcs)}:{bucket(a.bucket_min)}", "ingest",
                                  lambda ctx, lg=lg: ingest_league(con, lg, srcs)) for lg in ordering}
            for lg, f in futs.items():
                results[lg] = f.result()
    if fair and not any((results.get(k) or {}).get("state")=="failed" for k in ordering):
        refreshed = any((row.get("result") or {}).get("kalshi", {}).get("repriced")
                        for row in results.values() if row.get("state") == "done")
        kalshi_cycle.finish(started, sum(len(kalshi.SERIES.get(k, {})) for k in ordering), refreshed=refreshed,
                            recovery_only=bool(plan and plan.get("recovery_only")))
    results["rss_mb"] = rss_mb()
    results["store_mb"] = round(store.size_mb(), 1)
    _print(results)
    # 2026-11-05: a paused ingest exited 0 in ~1 s, so the scheduler logged success while every feed went stale for ~14 h
    paused = [lg for lg in a.leagues if (results.get(lg) or {}).get("state") == "failed"
              and "ingestion paused" in str((results.get(lg) or {}).get("error") or "")]
    if paused and len(paused) == len(a.leagues):
        raise SystemExit(3)
    return results


def _after_final(con, events):
    """Try only these games against existing sealed rows. No training or forecast writes."""
    if not events or con.in_transaction or os.environ.get("SPORTS_FORECAST", "").strip().lower() not in (
            "1", "true", "yes", "on"):
        return {}
    try:
        from .model import fwdrec
        if not fwdrec.settle_enabled():
            return {}
        res = fwdrec.settle(con, now=now_utc(), budget_s=6.0, max_events=16, max_rows=1500,
                            only_events=tuple(dict.fromkeys(reversed(events))))
        return {k: res[k] for k in ("played", "void", "waiting", "events", "timing_unresolved",
                                    "errors", "budget_stopped", "seconds") if k in res}
    except Exception as exc:  # noqa: BLE001 - the forward job remains the recovery path
        return {"error": type(exc).__name__}


def cmd_settle(a, con):
    flags.require("SPORTS_INGEST")
    jobs = Jobs(con)
    since = getattr(a, "since", None)
    if since and len(since) == 10:
        since += "T00:00:00Z"
    leagues = a.leagues or ["nba", "nfl"]
    t0, stage_s = time.time(), []
    scheduled = (not since and getattr(a, "no_post", False) and
                 (getattr(a, "bucket_min", None) or 60) == 60 and
                 os.environ.get("SPORTS_FAST_FINALS_1214", "1").strip().lower() in ("1", "true", "yes", "on"))
    out, recent, events = {}, {}, []
    for i, lg in enumerate(leagues):
        if since:                                       # explicit backfill: its own job key (never 'done' by an hourly run)
            out[lg] = jobs.run(f"settle-backfill:{lg}:{since}:{bucket(10)}", "settle",
                               lambda ctx, lg=lg: settle_league(con, lg, ctx, since=since, max_catchup=10 ** 6))
        else:
            out[lg] = jobs.run(f"settle:{lg}:{bucket(getattr(a, 'bucket_min', None) or 60)}", "settle",
                               lambda ctx, lg=lg: settle_league(con, lg, ctx))
        if scheduled and lg in ("nba", "nfl"):
            if out[lg].get("state") == "skipped":
                out[lg] = jobs.run(f"settle-recent:{lg}:{bucket(15)}", "settle",
                                   lambda ctx, lg=lg: settle_league(con, lg, ctx, quick_finals=True))
                recent[lg] = {"state": out[lg].get("state")}
                if out[lg].get("state") == "done":
                    recent[lg].update((out[lg].get("result") or {}).get("recent") or {})
            if out[lg].get("state") == "done":
                events.extend((out[lg].get("result") or {}).get("fresh_events") or ())
        if out[lg].get("still_running"):
            # bug sweep #12 review: the timed-out settle's thread is still writing on this connection. Nothing else
            # (the next league, results, learning) runs beside it; the caller ends the process (main -> os._exit).
            for rest in leagues[i + 1:]:
                out[rest] = {"state": "not_run", "error": f"{lg} settle still running after its timeout"}
            out["still_running"] = True
            _print(out)
            return out
    stage_s.append(["settle", round(time.time() - t0, 1)])
    moved = {"moved_offers": _moved_summary(out, leagues)}   # admin ops settle_stages (SPORTS_SETTLE_CURRENT_REVISION)
    if getattr(a, "no_post", False):
        # 2026-11-08: the results ledger + model scorecard (~1,000 s and growing) ran in this process after settling,
        # so the job hit its 1,500 s kill every run (5 timeouts, 4 h backoff, settlement every ~4.5 h). They run as
        # the scheduler's "settle-post" job now (started right after this one); settlement itself is unchanged.
        if recent:
            moved["recent_finals"] = recent
        if events:
            moved["after_final"] = _after_final(con, events)
            if moved["after_final"]:
                stage_s.append(["after_final", round(time.time() - t0, 1)])
        _write_stages("settle_stages.json", stage_s, extra=moved)
        _print(out)
        return out
    post = _post_settle(leagues, con, stage_s, t0, "settle_stages.json", stages_extra=moved)
    out.update(post)
    _print(out)
    return out


def _moved_summary(out, leagues):
    """{league: {moved, moved_skipped, skip_on, examples, check_s[, error]}} from each league's settle job result (a
    'skipped' job repeats its earlier result; a failed one has none -> None)."""
    res = {}
    for lg in leagues:
        r = (out.get(lg) or {}).get("result") if isinstance(out.get(lg), dict) else None
        if not isinstance(r, dict) or "moved" not in r:
            res[lg] = None
            continue
        res[lg] = {"moved": r.get("moved", 0), "moved_skipped": r.get("moved_skipped", 0),
                   "skip_on": current_revision_on(), "examples": (r.get("moved_examples") or [])[:MOVED_EXAMPLES_MAX],
                   "check_s": r.get("moved_check_s")}
        if r.get("settle_io"):
            res[lg]["settle_io"] = r["settle_io"]
        if r.get("moved_error"):
            res[lg]["error"] = r["moved_error"]
    return res


def _write_stages(name, stage_s, finished=True, extra=None):
    """admin ops: seconds since start at the end of each stage (settle_stages.json / settle_post_stages.json /
    results_ledger_stages.json); extra: e.g. the scorecard counters of settle-post (GET /api/sports/admin/ops)."""
    try:
        (config.DATA_DIR / name).write_text(json.dumps({"at": now_utc(), "stage_s": stage_s, "finished": finished,
                                                        **(extra or {})}))
    except OSError:
        pass


LEARNING_COUNTERS = ("events_read", "events_unchanged", "events_scored", "partial", "events_left", "interrupted",
                     "forecasts_read", "forecasts_already_scored", "offers_read", "scorecard_rows_added",
                     "diagnostics_added", "window_from", "main_s", "signature_reuses")


def _learning_counters(res):
    """The model_learning counters for the stages file (ops): what the run read, skipped and left."""
    if not isinstance(res, dict):
        return None
    out = {k: res[k] for k in LEARNING_COUNTERS if k in res}
    if "error" in res:
        out["error"] = res["error"]
    if isinstance(res.get("shadow"), dict):
        out["shadow"] = res["shadow"]
    return out


def _line_closings(leagues, con, out, budget_s):
    """lu-1 closings index (sports/line_vs_usual.py, SCOUT_LINE_USUAL on unless "0"; weight 0): the closing standard pick'em
    line of the offers of games that started 3 h+ ago, resumable. It takes a slice from the FRONT of the job's budget
    (CLOSINGS_SHARE of it, at most CLOSINGS_BUDGET_S; the scorecards keep the job's own deadline and resume per event), so
    the job still ends near its budget. With no budget (a manual `python -m sports.worker settle` without --no-post) the
    slice is CLOSINGS_MANUAL_S in total. -> seconds spent, or None when off. Never breaks settlement."""
    try:
        from . import line_vs_usual
        if not line_vs_usual.enabled():
            return None
        t = time.time()
        total = min(CLOSINGS_BUDGET_S, CLOSINGS_SHARE * budget_s) if budget_s else CLOSINGS_MANUAL_S
        per = total / max(1, len([lg for lg in leagues if lg in ("nba", "nfl")]))
        out["line_closings"] = {lg: line_vs_usual.fill(lg, budget_s=per, scon=con) for lg in leagues if lg in ("nba", "nfl")}
        return round(time.time() - t, 2)
    except Exception as e:                              # noqa: BLE001
        out["line_closings"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        return None


LC_KEYS = ("events", "offers", "closings", "idents_read", "pending", "skipped", "stopped", "stopped_event", "compared",
           "compare_s", "listing_s", "seconds", "compare_error", "error",
           "discovery", "eligibility", "elig_rows", "elig_s",     # lc-3: discovery pages / cursor, el-1 checks
           "revisit", "reread",                                     # lc-4: revisit queue step, one-time one-sided re-read
           "sides")                                                # lc-6: side-availability backfill (closings_sides)


def _closings_counters(lc):
    """lf-2: the compact per-league summary of this run's closings pass for the stages file (admin ops), so a pass that
    writes nothing says why (listing time, the event it stopped in and how far it got). Bounded: fixed keys only."""
    if not isinstance(lc, dict):
        return None
    if "error" in lc and not isinstance(lc.get("error"), dict):
        return {"error": lc["error"]}
    return {lg: {k: r.get(k) for k in LC_KEYS if k in r} for lg, r in lc.items() if isinstance(r, dict)}


SHADOW_PAYLOAD_S = 40.0                 # storage-diet-1221: slice of each settle-post run (SPORTS_SHADOW_PAYLOAD_S)


def _shadow_payload(deadline):
    """storage-diet-1221: move research texts older than the kept days of model/shadow.db into its compressed table, from this pass's
    unused budget only and after everything else. Adds up to SHADOW_PAYLOAD_S to a run while there is a backlog, never past its
    budget; never fails a settle-post run."""
    try:
        from .model import shadow_payload
        most = float(os.environ.get("SPORTS_SHADOW_PAYLOAD_S") or SHADOW_PAYLOAD_S)
        left = min(most, deadline - time.time() - 5.) if deadline else most
        if left < 2.:
            return None
        return shadow_payload.run(budget_s=left)
    except Exception as exc:                        # noqa: BLE001 - upkeep is never a settlement dependency
        return {"state": "error", "type": type(exc).__name__}


def _price_evidence(deadline, scored):
    """Low-priority recovery after both scorecards, only from unused time in this pass.

    Never add a competing slot, extend the settle-post budget, open a data source
    on a member read or fail a settlement because a comparison is unavailable.
    """
    if not deadline or os.environ.get("SPORTS_FORECAST", "").lower().strip() not in {"1", "on", "true", "yes"}:
        return None
    try:
        from . import paired_cache, scheduler
        if not paired_cache.enabled() or not scheduler.standard():
            return None
        if not isinstance(scored, dict) or any(scored.get(k) for k in ("error", "partial", "interrupted")):
            return {"state": "waiting_for_scorecard"}
        shadow = scored.get("shadow") or {}
        if any(shadow.get(k) for k in ("error", "partial", "interrupted")):
            return {"state": "waiting_for_shadow"}
        # Leave 86 MB for the streaming decoder. The local 5k-part read peaked at 30 MB.
        cap = float(os.getenv("SPORTS_JOB_SETTLE_POST_CAP_MB") or 270)
        used = rss_mb()
        if not used or used + 86 > min(270, cap):
            return {"state": "memory_reserve"}
        left = min(18., deadline - time.time() - 5.)
        if left < 2.:
            return {"state": "no_spare_time"}
        return paired_cache.run(config.DATA_DIR, budget=left)
    except Exception as exc:                        # noqa: BLE001 - research is never a settlement dependency
        return {"state": "error", "type": type(exc).__name__}


def _post_settle(leagues, con, stage_s, t0, stages_name, budget_s=None, ledger=True, stages_extra=None):
    """The bookkeeping after settling: the model + shadow scorecards, then (ledger=True) the results ledger per league.
    Never breaks settlement. The stages file is written after each stage, so a killed run still says how far it got.
    Scorecards FIRST (2026-11-08 review): they resume per event (learning.on_settled / shadow.settle marks), while the
    ledger is rebuilt in full each run - a ledger that is killed (cap / timeout) can no longer starve the scorecards.
    budget_s (settle-post, stall 2026-11-09; strict since 2026-11-20): the scorecards stop once it is spent (checked per
    forecast) - the work done so far is kept, the next run resumes. None = no limit (manual runs, settle without
    --no-post). ledger=False (settle-post since 2026-11-20): the ledger is the `results-ledger` job's - inside
    settle-post it took 430-650 s after the scorecards and pushed the job past its 1,500 s kill."""
    out = {}
    deadline = (t0 + budget_s) if budget_s else None
    lu_s = _line_closings(leagues, con, out, budget_s)
    try:                                                # model scorecard + diagnostic queue (sports/model/learning.py)
        from .model import learning                     # never breaks settlement
        out["model_learning"] = learning.on_settled(con, deadline=deadline)
    except Exception as e:                              # noqa: BLE001
        out["model_learning"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    stage_s.append(["model_learning", round(time.time() - t0, 1)])
    counters = {"model_learning": _learning_counters(out["model_learning"]), **(stages_extra or {}),
                **({"line_closings_s": lu_s} if lu_s is not None else {}),
                **({"line_closings": _closings_counters(out.get("line_closings"))} if lu_s is not None else {})}
    if not ledger:
        recovered = _price_evidence(deadline, out["model_learning"])
        if recovered is not None:
            counters["paired_prices"] = out["paired_prices"] = recovered
            stage_s.append(["paired_prices", round(time.time() - t0, 1)])
        _write_stages(stages_name, stage_s, finished=False, extra=counters)
        moved = _shadow_payload(deadline)
        if moved is not None:
            counters["shadow_payload"] = out["shadow_payload"] = moved
            if moved.get("texts"):
                stage_s.append(["shadow_payload", round(time.time() - t0, 1)])
        _write_stages(stages_name, stage_s, extra=counters)
        return out
    _write_stages(stages_name, stage_s, finished=False, extra=counters)
    out["results"] = _write_ledgers(leagues, con)
    stage_s.append(["results", round(time.time() - t0, 1)])
    _write_stages(stages_name, stage_s, extra=counters)
    return out


def _write_ledgers(leagues, con, stage_s=None, t0=None, stages_name=None):
    from . import snapshots                             # Results ledger (never breaks settlement)
    res = {}
    for lg in leagues:
        if lg not in snapshots.LEAGUES:
            continue
        try:
            res[lg] = snapshots.write_results(con, lg)
        except Exception as e:                          # noqa: BLE001
            res[lg] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        if stage_s is not None:
            stage_s.append([f"results:{lg}", round(time.time() - t0, 1)])
            _write_stages(stages_name, stage_s, finished=False)
    return res


def cmd_settle_post(a, con):
    """python -m sports.worker settle-post nba nfl: the model / shadow scorecards from the settlements already stored
    (the scheduler starts it after each settle run). Also maintains the optional derived price index in spare time. Never writes a settlement. The
    results ledger is its own job since 2026-11-20 (`results-ledger`)."""
    flags.require("SPORTS_INGEST")
    leagues = a.leagues or ["nba", "nfl"]
    out = _post_settle(leagues, con, [], time.time(), "settle_post_stages.json",
                       budget_s=getattr(a, "budget_s", None), ledger=False)
    _print(out)
    return out


def _ledger_order(leagues):
    """Oldest results.json first, so a run killed after one league never starves the other."""
    from . import snapshots

    def age(lg):
        try:
            return (snapshots.snap_root() / lg / "results.json").stat().st_mtime
        except OSError:
            return 0.0
    return sorted(leagues, key=lambda lg: (age(lg), leagues.index(lg)))


def cmd_results_ledger(a, con):
    """python -m sports.worker results-ledger nba nfl: <league>/results.json (admin Results ledger + the board's
    settled-by-model counts) from the stored settlements - its own scheduler job since 2026-11-20 (it was the second
    half of settle-post). Reads the store only; writes only results.json - the same file (snapshots.write_results).
    ledger-incr-1211 (live 2026-12-11: killed at its 1,500 s timeout, NBA alone 1,492.8 s): incremental by default -
    only events whose settlements / forecasts changed are read again, within --budget-s, resumed by the next run
    (sports/ledger_incr.py; the file is byte-identical to the full rebuild). --full = the old unbounded full rebuild
    (manual / admin; ignores --budget-s and the checkpoint)."""
    flags.require("SPORTS_INGEST")
    from . import ledger_incr, snapshots
    leagues = [lg for lg in _ledger_order(list(a.leagues or ["nba", "nfl"])) if lg in snapshots.LEAGUES]
    stage_s = []
    t0 = time.time()
    name = "results_ledger_stages.json"
    if getattr(a, "full", False):
        out = {"results": _write_ledgers(leagues, con, stage_s, t0, name)}
        _write_stages(name, stage_s, extra={"mode": "full"})
    else:
        out = ledger_incr.run(con, leagues, budget_s=getattr(a, "budget_s", None), t0=t0, stage_s=stage_s,
                              write_stages=lambda s, fin, extra: _write_stages(name, s, finished=fin, extra=extra))
    _print(out)
    return out


def _still_running(res):
    """True when a job of this step timed out and its thread is still running on the shared connection."""
    if not isinstance(res, dict):
        return False
    return bool(res.get("still_running")) or any(isinstance(v, dict) and v.get("still_running") for v in res.values())


def cmd_loop(a, con):
    """ingest every --every minutes; Kalshi only every --kalshi-every minutes (its quotes are the store's largest
    writer: ~2,700 price revisions per league per read on 2026-10-23); settle hourly."""
    flags.require("SPORTS_INGEST")
    last_settle, last_kalshi = 0.0, 0.0
    base = tuple(s.strip() for s in a.sources.split(",")) if a.sources else SOURCES
    while True:
        rss = rss_mb()
        if rss and rss > MAX_MB:
            print(f"rss {rss:.0f} MB > {MAX_MB} MB: exiting for a clean restart", file=sys.stderr, flush=True)
            return 3
        try:
            srcs = base
            if "kalshi" in base and time.time() - last_kalshi < a.kalshi_every * 60:
                srcs = tuple(x for x in base if x != "kalshi")
            elif "kalshi" in base:
                last_kalshi = time.time()
            res = cmd_ingest(argparse.Namespace(leagues=a.leagues, sources=",".join(srcs), bucket_min=a.bucket_min), con)
            if _still_running(res):                     # bug sweep #12 review: never a second writer beside it
                return {"still_running": True, "step": "ingest"}
            if time.time() - last_settle > 3600:
                res = cmd_settle(argparse.Namespace(leagues=a.leagues), con)
                if _still_running(res):
                    return {"still_running": True, "step": "settle"}
                last_settle = time.time()
        except BudgetExceeded as e:
            print(str(e), file=sys.stderr, flush=True)
        except Exception:                               # noqa: BLE001 - one bad cycle never stops the loop
            traceback.print_exc()
        time.sleep(max(60, a.every * 60))


def cmd_forecast(a, con):
    """sharp-2 market-only research forecasts for every gradable stored pick'em offer (writes: SPORTS_INGEST)."""
    flags.require("SPORTS_INGEST")
    from . import sharp2
    out = {lg: sharp2.record_league(con, lg, now_utc()) for lg in (a.leagues or ["nba", "nfl"])}
    _print(out)
    return out


def cmd_coverage(a, con):
    from . import coverage
    rep = coverage.report(con)
    _print(rep) if a.json else print(coverage.render_text(rep))
    return rep


def cmd_verify(a, con):
    flags.require("SPORTS_INGEST")
    from . import coverage
    rep = coverage.verify_kalshi_vs_espn(config.league(a.league), a.date)
    _print(rep)
    return rep


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.worker", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    for name in ("ingest", "loop"):
        s = sub.add_parser(name)
        s.add_argument("leagues", nargs="+")
        s.add_argument("--sources")
        s.add_argument("--bucket-min", type=int, default=5)
        if name == "loop":
            s.add_argument("--every", type=int, default=10)
            s.add_argument("--kalshi-every", type=int, default=30)
    s = sub.add_parser("books")
    s.add_argument("leagues", nargs="+")
    s = sub.add_parser("settle")
    s.add_argument("leagues", nargs="*")
    s.add_argument("--since", help="backfill: settle every stored game started since this date (YYYY-MM-DD)")
    s.add_argument("--bucket-min", type=int, default=60, help="idempotency bucket of the scheduled run")
    s.add_argument("--no-post", action="store_true",
                   help="settle only: the results ledger and scorecards run as `settle-post` (scheduler job)")
    s = sub.add_parser("settle-post")
    s.add_argument("leagues", nargs="*")
    s.add_argument("--budget-s", type=float, default=None,
                   help="stop the scorecards after this many seconds (checked per forecast; resumed next run)")
    s = sub.add_parser("results-ledger")
    s.add_argument("leagues", nargs="*")
    s.add_argument("--budget-s", type=float, default=None,
                   help="stop reading changed events after this many seconds, assembly included (resumed next run)")
    s.add_argument("--full", action="store_true",
                   help="the old full rebuild of every league (unbounded; no checkpoint) - manual / admin")
    s = sub.add_parser("forecast")
    s.add_argument("leagues", nargs="*")
    s = sub.add_parser("coverage")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("verify")
    s.add_argument("league")
    s.add_argument("--date", required=True)
    sub.add_parser("jobs")
    s = sub.add_parser("train")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    a = p.parse_args(argv)
    if a.cmd == "train":
        flags.require("SPORTS_TRAIN")                   # a refused command sets no memory cap on its process
    cap = apply_memory_cap() if a.cmd in ("ingest", "loop", "books", "settle", "settle-post", "results-ledger",
                                          "train") else None
    if a.cmd == "train":
        from .model import jobs as model_jobs           # model agent's registered training jobs (sports/model/jobs.py)
        return model_jobs.main(a.rest)
    with store.opened() as con:
        if a.cmd == "migrate":
            _print({"schema_level": store.migrate(con), "path": str(store.db_path())})
            return
        if cap:
            print(f"memory cap: {cap}", file=sys.stderr)
        res = {"ingest": cmd_ingest, "loop": cmd_loop, "books": cmd_books, "settle": cmd_settle,
               "settle-post": cmd_settle_post, "results-ledger": cmd_results_ledger,
               "coverage": cmd_coverage, "verify": cmd_verify, "forecast": cmd_forecast, "jobs": lambda a, con: _print(Jobs(con).list())}[a.cmd](a, con)
        if a.cmd in ("ingest", "loop", "settle") and _still_running(res):
            # bug sweep #12 review: a timed-out job's thread is still writing on this connection. End the process now
            # (no close of the connection under it, no wait on it); SQLite rolls back its open batch, and the job is
            # resumed from its cursor by the next run.
            print("a timed-out job is still running: exiting for a clean restart", file=sys.stderr, flush=True)
            sys.stdout.flush()
            os._exit(4)
        return res


if __name__ == "__main__":
    try:
        main()
    except flags.FlagOff as e:
        raise SystemExit(str(e))
