"""
The LoL data-center worker: ONE separate, low-priority process (never inside the web process - the 700-concurrent rule).
server.py only spawns it (python -m lol.center.worker) and restarts it with backoff; it never imports lol (the lol
package's isolation rule). The admin pages read the files this worker writes and the archive database read-only.

Inside the worker:
- markets thread: polls Underdog and PrizePicks LoL every LOL_ARCHIVE_EVERY s (default 120) into the quote archive
- riot thread: LoL Esports (no login) - next 7 days' schedule and last 3 days' results every 30 min, 12-month
  backfill in between (riot.py)
- ingest thread: Leaguepedia units one at a time through the shared pacer
- build thread: when any source changed, every 30 min: the canonical build and the coverage report; the offer ->
  series / player links every 10 min
- main thread: writes status.json / coverage.json / quarantine.json / links.json in DATA_DIR/lol/center every 60 s
  (atomic); exits when the parent server is gone
- malloc-trim thread: hands freed memory back to the OS every 60 s (glibc arenas capped at 2 before any thread starts);
  the worker is first in line for the kernel OOM killer (oom_score_adj 900), never the web process

- once per UTC day (from 06:00, right after the settle step): the A16 1 lc-1 decision as a child process
  (`python -m lol.cal autofit`; log <LOL_DATA_DIR>/model/lol_cal_log.jsonl), skipped when nothing new settled

Switches (environment): LOL_CAL_AUTOFIT=0 no daily lc-1 run; LOL_ARCHIVE=0 no market polling; LOL_LP=0 no Leaguepedia; LOL_LE=0 no LoL Esports. (LOL_DATA=0, read by server.py,
starts nothing.) No member page reads any of this; member LoL pages are not released.
"""
import json
import os
import random
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager

from . import store

OUT = store.db_path().parent
BUILD_EVERY_S = 1800
LINK_EVERY_S = 600
HANDOFF_BATCH = int(os.environ.get("LOL_HANDOFF_BATCH", "5000"))   # inbox records imported per loop (about once a minute)
STATE = {"started_at": None, "markets": {}, "ingest": {}, "riot": {}, "build": None, "links": None, "forecasts": None,
         "settled": None, "errors": []}


# 2026-10-18 memory: the worker reached ~445 MB before any build and 532 MB during one, while the container stood at 2,100 of
# 2,147 MB. Which step? A sampler reads this process's resident memory every 0.5 s and credits it to every step running at
# that moment; a peak while no step runs is "unattributed" (e.g. the LoL Esports pass). Measurement only.
MEM = {"stages": {}, "active": {}, "unattributed": {"peak_mb": 0.0}}



# glibc malloc (Linux / Render): each of this worker's threads gets its own malloc arena, and the memory a heavy step frees
# stays in those arenas instead of going back to the OS, so the worker's resident memory ratchets up between restarts
# (2026-10-29/30, no deploy for 17 h: 134 -> ~430 MB). The web process has handled this since 2026-10-18
# (membudget.tune_allocator), but the worker is a separate process and inherits neither setting. Same treatment here:
# cap the arenas before any thread starts, hand freed memory back every minute. Changes no data and no computation.
ALLOC = {"arena_max": None, "trims": 0, "last_trim_freed_mb": None, "platform": None}


def _trim_once(libc, collect=False):
    """One trim: optionally a full gc pass (reference cycles), then malloc_trim(0); records what it gave back."""
    import gc
    before = _rss()
    if collect:
        ALLOC["gc_freed"] = gc.collect()
    libc.malloc_trim(0)
    after = _rss()
    ALLOC["trims"] += 1
    if before is not None and after is not None:
        ALLOC["last_trim_freed_mb"] = round(before - after, 1)


def _tune_allocator(arenas=2, trim_every=60):
    """Cap glibc's arenas and start the trim thread. False (and nothing changed) off Linux / glibc."""
    import ctypes
    try:
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        ALLOC["platform"] = "no glibc - not tuned"
        return False
    M_ARENA_MAX = -8
    ALLOC["arena_max"] = arenas if libc.mallopt(M_ARENA_MAX, arenas) == 1 else None
    ALLOC["platform"] = "glibc"

    def loop():
        n = 0
        while True:
            time.sleep(trim_every)
            n += 1
            try:
                _trim_once(libc, collect=n % 5 == 0)
            except Exception:                              # noqa: BLE001 - a trim never stops the worker
                pass
    threading.Thread(target=loop, daemon=True, name="lol-malloc-trim").start()
    return True


def _prefer_oom_kill(path="/proc/self/oom_score_adj", score=900):
    """First in line for the kernel's OOM killer, as the sports service's jobs are (sports/scheduler.py): if the
    container reaches its memory limit, the kernel ends this worker - server.py restarts it with backoff - instead of the
    web process members are on (2026-10-31 05:40 UTC: the container's anonymous memory peaked at 1,884 of 2,147 MB while
    the worker held 617 MB). An unprivileged process may raise its own score; children inherit it. No-op off Linux."""
    try:
        with open(path, "w") as f:
            f.write(str(score))
    except OSError:
        return False
    ALLOC["oom_score_adj"] = score
    return True


def _market_odds(team, opponent, start):
    """The match-winner price for a forecast record (lol/odds.py, Polymarket; cached 60 s per process)."""
    from .. import odds
    return odds.match_odds(team, opponent, start)

def _rss():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        return None
    return None


def _mem_sampler(every=0.5):
    while True:
        time.sleep(every)
        r = _rss()
        if r is None:
            return
        act = list(MEM["active"].values())
        for cur in act:
            cur["peak"] = max(cur["peak"], r)
        if not act and r > MEM["unattributed"]["peak_mb"]:
            MEM["unattributed"] = {"peak_mb": round(r, 1), "at": store.now_iso()}


class stage:
    """with stage("export"): ... - records the step's start / peak / end resident memory and its duration."""

    def __init__(self, name):
        self.name = name

    def __enter__(self):
        r = _rss()
        MEM["active"][self.name] = {"peak": r or 0.0, "start": r, "t0": time.time()}
        return self

    def __exit__(self, *exc):
        cur = MEM["active"].pop(self.name, None)
        if cur is not None:
            r = _rss()
            peak = max(cur["peak"], r or 0.0)
            st = MEM["stages"].setdefault(self.name, {"runs": 0, "peak_mb": 0.0})
            st["runs"] += 1
            st["last"] = {"at": store.now_iso(), "seconds": round(time.time() - cur["t0"], 1),
                          "start_mb": round(cur["start"], 1) if cur["start"] is not None else None,
                          "peak_mb": round(peak, 1) if r is not None else None, "end_mb": round(r, 1) if r is not None else None}
            if r is not None and peak > st["peak_mb"]:
                st["peak_mb"], st["peak_at"] = round(peak, 1), store.now_iso()
        return False


def _err(where, e):
    STATE["errors"] = (STATE["errors"] + [{"at": store.now_iso(), "where": where, "error": f"{type(e).__name__}: {str(e)[:300]}"}])[-20:]


def _rollback(con):
    try:
        con.rollback()
    except Exception:
        pass


def _open_worker_store(name, prepare=None):
    """Open a long-lived loop's local store. Exhausting SQLite's startup
    retries must not leave a healthy heartbeat with a dead worker thread.
    No provider call or fit runs inside this retry loop."""
    wait = 15
    while True:
        con = None
        try:
            con = store.connect()
            return con, prepare(con) if prepare else None
        except (sqlite3.OperationalError, OSError) as exc:
            if con is not None:
                try:
                    con.close()
                except (sqlite3.Error, OSError):
                    pass
            _err(name + ":startup", RuntimeError(f"Local store unavailable ({type(exc).__name__}), retry in {wait}s"))
            time.sleep(wait)
            wait = min(300, 2 * wait)


def _step(con, name, fn):
    """One build-loop stage: its result, or None after recording the error (the loop goes on to the next stage)."""
    try:
        with stage(name):
            return fn()
    except Exception as e:
        _err(name, e)
        _rollback(con)
        return None


def _write(name, obj):
    tmp = OUT / (name + ".tmp")
    tmp.write_text(json.dumps(obj, default=str))
    os.replace(tmp, OUT / name)


AUTOFIT_TIMEOUT_S = 900
# es-stale-1211: the day is stamped only after a run SUCCEEDS (exit 0, or a skip because nothing new settled). A failed or timed-out
# run is retried AUTOFIT_RETRY_S later, doubling (30 min, then 60 min), at most AUTOFIT_MAX_TRIES a UTC day. Each try is recorded
# in meta BEFORE its child starts, so a worker that dies mid-fit still uses up that try (never an unbounded retry loop). A second
# fit on the same settlements never happens: the child itself skips when the stored signature equals the last completed run's.
AUTOFIT_RETRY_S = 1800
AUTOFIT_MAX_TRIES = 3
REPO = __import__("pathlib").Path(__file__).resolve().parents[2]


def _lc1_error(cal, today, out, why):
    cal.append_log(cal.log_path(), [{"date": today, "at": out["at"], "market": "*", "action": "error", "why": why[-300:]}])
    return out


def lc1_autofit(con, now=None, run=None):
    """A16 1: once per UTC day (first cycle at or after cal.AUTOFIT_HOUR), right after settlement, the A14 lc-1 decision.
    Nothing new settled -> one skip line, no child. Otherwise `python -m lol.cal autofit` runs as a child process (numpy and the
    fit never enter this worker's memory), single-threaded, bounded by AUTOFIT_TIMEOUT_S. Done for the day only on success; a failed
    or timed-out run is retried with bounded backoff (AUTOFIT_RETRY_S, AUTOFIT_MAX_TRIES). -> summary dict, or None when not due /
    disabled / waiting for its retry."""
    from datetime import datetime, timezone
    from .. import cal
    if not cal.autofit_enabled():
        return None
    now = now or datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    if now.hour < cal.AUTOFIT_HOUR or store.get_meta(con, "lc1_autofit_day") == today:
        return None
    tries = store.get_meta(con, "lc1_autofit_try")
    if not isinstance(tries, dict) or tries.get("day") != today:
        tries = {"day": today, "n": 0, "next": None}
    if tries["n"] >= AUTOFIT_MAX_TRIES or (tries.get("next") and now.timestamp() < tries["next"]):
        return None
    with turn("lol-lc1-fit", 300) as mine:
        return _lc1_autofit(con, now, run, cal, today, tries) if mine else None


def _lc1_autofit(con, now, run, cal, today, tries):
    import subprocess
    tries = dict(tries, n=tries["n"] + 1, next=now.timestamp() + AUTOFIT_RETRY_S * 2 ** tries["n"])
    store.set_meta(con, "lc1_autofit_try", tries)
    con.commit()
    retry = {"try": tries["n"], "retry_at": store.now_iso(tries["next"]) if tries["n"] < AUTOFIT_MAX_TRIES else None}

    def done():
        store.set_meta(con, "lc1_autofit_day", today)
        con.commit()
    sig = cal.settle_signature(con)
    if cal.skip_if_unchanged(sig, today):
        done()
        return {"at": store.now_iso(), "skipped": True, "signature": sig}
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    run = run or subprocess.run
    t0 = time.time()
    try:
        r = run([sys.executable, "-m", "lol.cal", "autofit", "--db", str(store.db_path())], cwd=str(REPO), env=env,
                capture_output=True, text=True, timeout=AUTOFIT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        out = dict({"at": store.now_iso(), "seconds": round(time.time() - t0, 1), "code": None,
                    "error": f"timeout after {AUTOFIT_TIMEOUT_S} s"}, **retry)
        return _lc1_error(cal, today, out, f"autofit timeout after {AUTOFIT_TIMEOUT_S} s")
    except Exception as e:                              # the child could not be started: a failed try like any other
        out = dict({"at": store.now_iso(), "seconds": round(time.time() - t0, 1), "code": None,
                    "error": f"{type(e).__name__}: {str(e)[:300]}"}, **retry)
        return _lc1_error(cal, today, out, f"autofit not started: {type(e).__name__}")
    out = {"at": store.now_iso(), "seconds": round(time.time() - t0, 1), "code": r.returncode}
    if r.returncode != 0:
        out.update(error=(r.stderr or "")[-400:], **retry)
        return _lc1_error(cal, today, out, f"autofit exit {r.returncode}: {(r.stderr or '').strip()[-200:]}")
    done()                                              # exit 0: the child completed (its own state file is written)
    try:
        res = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return dict(out, error="no JSON from the child")
    out.update({k: res.get(k) for k in ("skipped", "rows", "sha", "on", "peak_rss_mb")})
    return out


# audit-1215 #31: the last autofit result is kept in store meta (beside lc1_autofit_day / lc1_autofit_try), so a restarted worker
# still reports it - STATE starts empty after every restart and /health read that as 'starting' inside the 25 h grace.
LC1_LAST_KEY = "lc1_autofit_last"


def lc1_remember(con, out):
    """Keep a non-None autofit summary in meta (None = not run this cycle: the kept one stays). Returns `out`."""
    if out is not None:
        store.set_meta(con, LC1_LAST_KEY, out)
        con.commit()
    return out


def lc1_last(con):
    """The autofit result for the status file: this process's own, else the one kept in meta by an earlier process."""
    return STATE.get("lc1_autofit") or store.get_meta(con, LC1_LAST_KEY)


def moneylines_loop():
    from .. import odds
    from . import winner_form
    while True:
        try:
            events, observed = odds.upcoming_events(with_time=True)
            doc = odds.series_winners(events, observed)
            if doc["games"]:
                try:
                    con = store.connect()
                    try:
                        winner_form.attach(con, doc)
                    finally:
                        con.close()
                except Exception as e:
                    _err("moneyline matchup history", e)
            _write("moneylines.json", doc)
        except Exception as e:
            _err("moneylines", e)
        time.sleep(300)


# esm-1211 bounded failure backoff per platform: after the second consecutive failed poll a platform skips polls for
# EVERY_S, doubling per further failure up to MKT_BACKOFF_MAX (well under the 15-minute quote limit and its 30-minute alert);
# a successful poll resets it. The other platform is unaffected. A failed poll still writes its market_polls row as before.
MKT_BACKOFF = {}
MKT_BACKOFF_MAX = 600
MKT_RETRY_AFTER_MAX = 6 * 3600   # audit-1215 #66: a server Retry-After is waited in full up to 6 h (only a garbage value is cut)


def market_due(platform, now):
    return now >= (MKT_BACKOFF.get(platform) or {}).get("next", 0.0)


def market_result(platform, ok, now, retry_after=None):
    if ok:
        MKT_BACKOFF.pop(platform, None)
        return
    from . import markets
    b = MKT_BACKOFF.setdefault(platform, {"fails": 0, "next": 0.0})
    b["fails"] += 1
    wait = 0.0 if b["fails"] <= 1 else min(MKT_BACKOFF_MAX, markets.EVERY_S * 2 ** (b["fails"] - 2))
    if retry_after:                                # audit-1215 #66: a provider Retry-After is honoured from the first failure
        wait = max(wait, min(float(retry_after), MKT_RETRY_AFTER_MAX))
    b["next"] = now + wait


def markets_loop():
    from . import markets
    con, _ = _open_worker_store("markets")
    while True:
        for platform in ("underdog", "prizepicks"):
            if not market_due(platform, time.time()):
                continue
            ok, ra = False, None
            try:
                with stage(f"markets:{platform}"):
                    res = markets.poll(con, platform)
                if res.get("held"):
                    # feeds-noblock-1221: the shared gate sent nothing - not a failed poll (no failure count); the
                    # last poll's state stays shown and this platform waits until the gate opens
                    b = MKT_BACKOFF.setdefault(platform, {"fails": 0, "next": 0.0})
                    b["next"] = max(b["next"], time.time() + float(res.get("retry_after") or 0))
                    continue
                STATE["markets"][platform] = dict(res, at=store.now_iso())
                ok = bool(STATE["markets"][platform].get("ok"))
                ra = STATE["markets"][platform].get("retry_after")
            except Exception as e:                 # a failure of one poll never stops the archive
                _err(f"markets:{platform}", e)
                try:
                    con.rollback()
                except Exception:
                    pass
            market_result(platform, ok, time.time(), retry_after=ra)
        time.sleep(markets.EVERY_S + random.uniform(-10, 10))


def ingest_loop():
    """Leaguepedia units only (a rate-limited unit can wait many minutes - the build has its own thread)."""
    from . import ingest
    con, _ = _open_worker_store("ingest")
    while True:
        try:
            u = ingest.next_unit(con)
            if u is None:
                STATE["ingest"]["idle_since"] = STATE["ingest"].get("idle_since") or store.now_iso()
                time.sleep(60)
            else:
                STATE["ingest"].pop("idle_since", None)
                STATE["ingest"]["current"] = [u[0], u[1] if u[0] != "ref" else [u[1][0], len(u[1][1])]]
                with stage("ingest"):
                    ok, agg = ingest.run_unit(con, u)
                STATE["ingest"]["last"] = {"unit": STATE["ingest"].pop("current"), "ok": ok, "at": store.now_iso(),
                                           **{k: agg.get(k) for k in ("rows", "new", "changed", "gone", "error") if agg.get(k) is not None}}
                if not ok:
                    time.sleep(300)
        except Exception as e:
            _err("ingest", e)
            try:
                con.rollback()
            except Exception:
                pass
            time.sleep(300)


def _memory():
    """This worker's resident memory now and at its peak (MB), where the platform reports it."""
    out = {}
    try:
        import resource                                   # Linux (Render): ru_maxrss in KB
        out["peak_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        pass
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["rss_mb"] = round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return out


def code_fingerprint():
    """sha256 of the code that turns source rows into the canonical history (identity, build, export)."""
    import hashlib
    from pathlib import Path
    h = hashlib.sha256()
    for name in ("build.py", "export.py", "store.py", "names.py"):
        h.update((Path(__file__).with_name(name)).read_bytes())
    return h.hexdigest()[:16]


def mark_rebuild_on_code_change(con):
    """A deploy that changes the build / identity / export code rebuilds the canonical history from the stored source
    records at the next build window, even when no source row changed (repairs apply without waiting for new data)."""
    fp = code_fingerprint()
    if store.get_meta(con, "build_code") != fp:
        store.set_meta(con, "build_code", fp)
        store.set_meta(con, "dirty", store.now_iso())
        con.commit()
        return True
    return False


# es-stale-1211: a failed export (the local history rewrite raising, or its Postgres mirror not written) used to wait for the next
# source change - the build had already cleared 'dirty', so nothing asked for it again. A successful build now records a durable
# 'export_pending' (meta, survives a worker restart); the export runs right after the build and, on failure, alone again after
# EXPORT_RETRY_S, doubling per failure up to BUILD_EVERY_S (5, 10, 20, then every 30 min - never more often than a build could
# have run it before). The build is not repeated for it. A success clears the flag; 'last_export' keeps its true time.
EXPORT_RETRY_S = 300
# Dec 23, 2026: the site ran out of memory at 14:15, 15:23 and 17:30 UTC, each time in the minute of this worker's half-hourly
# rebuild (1,031 MB then) while the learning or Dota child was at its own peak. A rebuild or export starts only while the container
# has this much room; otherwise it stays asked for and the next minute looks again. LOL_BUILD_ROOM_MB=0 = no check, as before.
ROOM = {"waited": 0, "since": None}


def _need_mb():
    try:
        return max(0.0, float(os.environ.get("LOL_BUILD_ROOM_MB", "400")))      # 250 MB row by row since 5251b9799 (700 before)
    except ValueError:
        return 400.0


@contextmanager
def turn(job, need=None, wait_s=1800):
    """Yields True while this is the only running helper job (membudget.take_turn), False when another one runs: the work stays asked
    for and the next minute asks again - this thread also makes the board, so it never waits here."""
    try:
        import membudget
        got = membudget.take_turn(job, _need_mb() if need is None else need, max_wait_s=wait_s)
    except Exception:                                      # noqa: BLE001 - as room(): never a reason to stop the history
        yield True
        return
    try:
        yield got is not None
    finally:
        if got is not None:
            got.release()


def room(what):
    """True when the container has room for a rebuild / export now (always true where nothing is measured)."""
    need = _need_mb()
    if need <= 0:
        return True
    try:
        import membudget
        got = membudget.worker_headroom(membudget.process_memory(), reserve_mb=need)
    except Exception:                                      # noqa: BLE001 - a failed measurement never stops the history
        return True
    if got["allowed"]:
        ROOM["since"] = None
        return True
    ROOM["waited"] += 1
    ROOM["since"] = ROOM["since"] or store.now_iso()
    ROOM["last"] = {"at": store.now_iso(), "job": what, "headroom_mb": got.get("headroom_mb"), "needs_mb": need}
    STATE["waiting_for_room"] = dict(ROOM)
    return False


def build_window(con, build, coverage):
    """One build window: the canonical build, then the coverage report (own stage), then the export is due."""
    try:
        with stage("build"):
            STATE["build"] = build.build(con)
    except Exception as e:
        _err("build", e)
        _rollback(con)
        return False
    _step(con, "coverage", lambda: _write("coverage.json", coverage.refresh(con)))
    store.set_meta(con, "export_pending", {"since": store.now_iso(), "tries": 0, "next": 0})
    con.commit()
    return True


def export_step(con, export, now=None):
    """The pending export when it is due -> its counts, or None (nothing pending / not due / failed: retried later)."""
    now = time.time() if now is None else now
    p = store.get_meta(con, "export_pending")
    if not isinstance(p, dict) or now < (p.get("next") or 0) or not room("export"):
        return None
    with turn("lol-export") as mine:
        return _export_now(con, export, now, p) if mine else None


def _export_now(con, export, now, p):
    err = None
    try:
        with stage("export"):
            counts = export.export(con)
        STATE["export"] = counts
        pg = counts.get("postgres") if isinstance(counts, dict) else None
        if isinstance(pg, dict) and pg.get("ok") is False:
            err = f"postgres mirror: {pg.get('error') or 'row counts differ'}"[:300]
    except Exception as e:
        _err("export", e)
        _rollback(con)
        counts, err = None, f"{type(e).__name__}: {str(e)[:200]}"
    if err is None:
        store.set_meta(con, "export_pending", None)
        con.commit()
        return counts
    n = int(p.get("tries") or 0) + 1
    store.set_meta(con, "export_pending", dict(p, tries=n, last_error=err, last_try=store.now_iso(now),
                                               next=now + min(BUILD_EVERY_S, EXPORT_RETRY_S * 2 ** (n - 1))))
    con.commit()
    STATE["export_pending"] = store.get_meta(con, "export_pending")
    return None


def first_build_s(con):
    """The first rebuild after a start waits until the web process is warm (15 min); the board and the forecasts go on with the last
    one meanwhile. Without a finished build there is nothing to show: 5 min, as before."""
    return 900 if os.environ.get("SCOUT_QUIET_START", "1") != "0" and store.get_meta(con, "built_at") else 300


def build_loop():
    """When any source changed: the canonical build, the coverage report and the export to the one LoL history (at
    most every BUILD_EVERY_S, the first after first_build_s). Every LINK_EVERY_S: offer -> series / player links, the pre-match
    forecasts, settlement of finished series, and the admin board."""
    from . import build, coverage, export, forecast, handoff, learning, line_usual_store, match, pg_home, slips
    def prepare(con):
        delay = first_build_s(con)
        mark_rebuild_on_code_change(con)
        return delay
    con, delay = _open_worker_store("build", prepare)
    t_build, t_link = time.time() - BUILD_EVERY_S + delay, 0.0
    while True:
        try:
            try:
                with stage("handoff"):
                    STATE["handoff"] = handoff.consume(con, limit=HANDOFF_BATCH)
            except Exception as exc:
                con.rollback()
                # A remote inbox outage must not stop local builds or disclose a DSN.
                STATE["handoff"] = {"error": type(exc).__name__, "at": store.now_iso()}
            move = pg_home.step(con)                             # one database instead of two; nothing to do once it is done
            if move:
                STATE["pg_move"] = move
            flag = store.db_path().parent / "rebuild.flag"       # admin request (/admin/lol/rebuild): build now
            if flag.exists():
                store.set_meta(con, "dirty", store.now_iso())
                con.commit()
                t_build = 0.0
                flag.unlink()
            if store.get_meta(con, "dirty") and time.time() - t_build > BUILD_EVERY_S and room("build"):
                # audit 12: an attempt always advances the clock - a failing build is retried at the next build window,
                # never every minute - and the links / forecasts / board below still run on the last good build
                with turn("lol-build") as mine:
                    if mine:
                        t_build, t_link = time.time(), 0.0
                        build_window(con, build, coverage)
            # es-stale-1211: the export a build asked for (or its bounded retry) - its own stage, never blocks the loop
            _step(con, "export_retry", lambda: export_step(con, export))
            if time.time() - t_link > LINK_EVERY_S and store.get_meta(con, "built_at"):
                t_link = time.time()
                # each stage on its own: one failing stage never skips settlement, board.json, learning or slips
                _step(con, "links", lambda: STATE.__setitem__("links", {"at": store.now_iso(), "counts": match.link_open_markets(con)}))
                if store.get_meta(con, "last_export"):
                    _step(con, "forecasts", lambda: STATE.__setitem__(
                        "forecasts", {"at": store.now_iso(), "counts": forecast.run(con, market=_market_odds)}))
                    _step(con, "settle", lambda: STATE.__setitem__("settled", {"at": store.now_iso(), "counts": forecast.settle_all(con)}))
                    # A16 1: the daily lc-1 decision right after settlement (child process; skipped when nothing new settled)
                    lc1 = _step(con, "lc1_autofit", lambda: lc1_autofit(con))
                    if lc1 is not None:
                        STATE["lc1_autofit"] = lc1
                        _step(con, "lc1_autofit_keep", lambda: lc1_remember(con, lc1))
                    # lu-1 (line_usual_store.py): closings + "line vs usual" blocks, own stage after the forecasts (never inside
                    # forecast_one), own file; SCOUT_LINE_USUAL=0 = off. A failure leaves the board as it was without the blocks.
                    lu1 = _step(con, "line_usual", lambda: line_usual_store.cycle(con))
                    if lu1 is not None:
                        STATE["line_usual"] = {"at": store.now_iso(), "counts": lu1}
                        if line_usual_store.on():
                            _step(con, "line_usual_summary", lambda: _write(line_usual_store.SUMMARY_FILE, line_usual_store.summary(con=con)))
                b = _step(con, "board", lambda: forecast.board(con))
                if b is not None:
                    if line_usual_store.on():
                        _step(con, "line_usual_board", lambda: line_usual_store.attach_board(b))
                    try:
                        with stage("slips_member"):
                            b["slips_member"] = slips.member_summary(con)    # recommended slips for members, or why none
                    except Exception as e:                              # never blocks the board itself
                        _err("slips_member", e)
                        _rollback(con)
                    # es-stale-1211: the last SUCCESSFUL forecast cycle's own time (STATE keeps it when a cycle fails; None until
                    # this worker's first cycle succeeds). Members' pages stop acting on rows once it is too old (esports_stale.py).
                    b["forecasts_at"] = (STATE.get("forecasts") or {}).get("at")
                    try:
                        from . import portraits
                        photos = portraits.sources(con)
                        if photos:
                            b["portrait_sources"] = photos  # private only, outside the forecast and market records
                    except Exception:
                        pass
                    _step(con, "board_write", lambda: _write("board.json", b))
                _step(con, "learning", lambda: _write("learning.json", learning.dashboard(con)))
                _step(con, "slips_preview", lambda: _write("slips.json", {
                    "at": store.now_iso(), "note": "preview: no slip is recommended while stakes are held at 0U",
                    "previews": [slips.build(con, pl, size, 5, mode, no_overlap=True, preview=True)
                                 for pl in ("underdog", "prizepicks") for size in (2, 3) for mode in ("mixed",)]}))
        except Exception as e:
            _err("build", e)
            _rollback(con)
        time.sleep(60)


def refit_loop():
    """Weekly candidate refits in their own thread (never blocks builds): the first one a week after the start, and
    only once both backfills are complete. Recorded, never promoted automatically."""
    from . import learning, riot
    def prepare(con):
        if not store.get_meta(con, "last_refit_at"):
            store.set_meta(con, "last_refit_at", store.now_iso())    # first refit: a week from now
            con.commit()
    con, _ = _open_worker_store("refit", prepare)
    while True:
        time.sleep(3600)
        try:
            done_le = (STATE.get("riot") or {}).get("backfill", {}).get("done")
            from . import ingest
            prog = ingest.progress(con)["tables"]
            done_lp = all(v["windows_done"] == v["windows"] for k, v in prog.items() if k in ingest.CORE)
            if done_le and done_lp:
                with stage("refit"):
                    rec = learning.maybe_refit(con)
                if rec:
                    STATE["refit"] = rec
        except Exception as e:
            _err("refit", e)


def grading_status():
    """Publish effective values in the worker process. Never require an import by the web app."""
    from .. import cal, lpf1_client as client
    weights, src = cal.load()
    return {"model": client.VERSION, "version": cal.VERSION, "cal": cal.enabled(), "autofit": cal.autofit_enabled(),
            "lpf1": client.enabled(), "markets": sorted(set(client.live_stats())), "source": src,
            "hash": (weights or {}).get("sha"),
            "active": sorted(k for k, p in ((weights or {}).get("params") or {}).items() if p.get("on"))}


def write_status():
    from . import cargo, ingest, markets
    con = store.connect()
    try:
        out = {"at": store.now_iso(), "pid": os.getpid(), "started_at": STATE["started_at"], "db": str(store.db_path()),
               "db_mb": round(store.db_path().stat().st_size / 1e6, 1) if store.db_path().exists() else None,
               "markets_live": STATE["markets"], "markets": markets.status(con), "ingest_live": STATE["ingest"], "riot": STATE["riot"],
               "ingest": ingest.progress(con), "pacer": cargo.PACER.view(),
               "leaguepedia_login": dict(cargo.LOGIN, configured=bool(cargo.credentials())),
               "last_build": store.get_meta(con, "last_build"), "links": STATE["links"],
               "riot_live_at": store.get_meta(con, "le_live_at"),     # esm-1211: the LoL Esports live read's own stored time
               "last_export": store.get_meta(con, "last_export"), "forecasts": STATE.get("forecasts"), "settled": STATE.get("settled"),
               "lc1_autofit": lc1_last(con), "lc1_autofit_try": store.get_meta(con, "lc1_autofit_try"),
               "export_pending": store.get_meta(con, "export_pending"), "room": ROOM, "wal": STATE.get("wal"),
               "history_handoff": STATE.get("handoff"), "last_history_import": store.get_meta(con, "last_handoff"),
               "quarantine": {r[0]: r[1] for r in con.execute(
                   "SELECT kind || ':' || reason, COUNT(*) FROM quarantine WHERE resolved_at IS NULL GROUP BY kind, reason")},
               "errors": STATE["errors"][-5:], "memory": dict(_memory(), stages=MEM["stages"], running=sorted(MEM["active"]),
                                                              unattributed=MEM["unattributed"], allocator=ALLOC)}
        quarantine = [dict(r) for r in con.execute("SELECT kind, skey, reason, detail, first_seen, last_seen FROM quarantine "
                                                   "WHERE resolved_at IS NULL ORDER BY last_seen DESC LIMIT 500")]
        links = [dict(r) for r in con.execute("SELECT l.*, e.player, e.team, e.opponent, e.start_time, e.stat, e.scope, e.line "
                                              "FROM market_links l JOIN market_state s ON s.platform = l.platform AND "
                                              "s.market_key = l.market_key JOIN market_events e ON e.id = s.last_event_id "
                                              "WHERE s.open = 1 ORDER BY e.start_time LIMIT 2000")]
    finally:
        con.close()
    try:
        out["grading"] = grading_status()
    except Exception:
        out["grading"] = None  # A diagnostic must not prevent the status heartbeat.
    _write("status.json", out)
    _write("quarantine.json", {"at": out["at"], "rows": quarantine})
    _write("links.json", {"at": out["at"], "rows": links})


# speed-storage-1217: lol.db-wal stood at 865 MB on 2026-12-17. SQLite reuses a write-ahead log but never shrinks it by itself, so one
# large import keeps its size on the disk for good. A TRUNCATE checkpoint first copies every committed page into lol.db and only then
# cuts the file: no row is lost. It runs on its own short-lived connection and gives up after WAL_WAIT_S when a reader or writer is
# busy (the next try is WAL_EVERY_S later). LOL_WAL_LIMIT_MB=0 = off.
WAL_EVERY_S, WAL_WAIT_S = 600, 1.0
_WAL = {"next": 0.0}


def trim_wal(now=None):
    """-> {before_mb, after_mb, busy, seconds} when the log was over its limit and a checkpoint ran, else None."""
    now = time.time() if now is None else now
    limit = float(os.environ.get("LOL_WAL_LIMIT_MB") or 128)
    if limit <= 0 or now < _WAL["next"]:
        return None
    _WAL["next"] = now + WAL_EVERY_S
    path = store.db_path()
    wal = path.with_name(path.name + "-wal")
    if not wal.exists() or wal.stat().st_size <= limit * 1048576:
        return None
    before, t0 = wal.stat().st_size, time.monotonic()
    con = sqlite3.connect(str(path), timeout=WAL_WAIT_S)
    try:
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()        # the long part: takes no write lock
        busy = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    finally:
        con.close()
    after = wal.stat().st_size if wal.exists() else 0
    return {"at": store.now_iso(), "before_mb": round(before / 1e6, 1), "after_mb": round(after / 1e6, 1), "busy": bool(busy),
            "seconds": round(time.monotonic() - t0, 2)}


def wal_loop():
    """Own thread: the first trim copies ~865 MB and must not hold up the status heartbeat."""
    while True:
        time.sleep(60)
        try:
            done = trim_wal()
            if done:
                STATE["wal"] = done
        except Exception as e:
            _err("wal", e)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    STATE["started_at"] = store.now_iso()
    parent = os.getppid()
    _tune_allocator()                                      # before any other thread: the arena cap applies to new arenas
    _prefer_oom_kill()
    threading.Thread(target=_mem_sampler, daemon=True, name="lol-mem").start()
    if os.environ.get("LOL_ARCHIVE", "1") != "0":
        threading.Thread(target=markets_loop, daemon=True, name="lol-markets").start()
        threading.Thread(target=moneylines_loop, daemon=True, name="lol-moneylines").start()
    if os.environ.get("LOL_LP", "1") != "0":
        threading.Thread(target=ingest_loop, daemon=True, name="lol-ingest").start()
    threading.Thread(target=wal_loop, daemon=True, name="lol-wal").start()
    threading.Thread(target=build_loop, daemon=True, name="lol-build").start()
    threading.Thread(target=refit_loop, daemon=True, name="lol-refit").start()
    if os.environ.get("LOL_LE", "1") != "0":
        from . import riot, portraits
        threading.Thread(target=portraits.loop, daemon=True, name="lol-portraits").start()
        threading.Thread(target=riot.loop, args=(STATE["riot"], stage), daemon=True, name="lol-riot").start()
    while True:
        try:
            write_status()
        except Exception as e:
            _err("status", e)
        time.sleep(60)
        if os.name == "posix" and os.getppid() != parent:     # the server is gone: stop too
            return 0


if __name__ == "__main__":
    sys.exit(main())
