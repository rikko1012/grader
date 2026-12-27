"""dota_forecast_worker.py - Dota line capture + frozen pre-match forecasts, in a low-priority process of its own.

SCOUT_DOTA_FORECAST_JOB=1 (default off). server.py then starts supervise() in a thread, which keeps ONE worker process running
(python -m dota_forecast_worker, `nice -n 15` / BELOW_NORMAL priority, MALLOC_ARENA_MAX=2), as lol_center_supervise does for
the LoL worker. With the flag off nothing is started, nothing is read and nothing is written. Nothing here runs in the web
process or on a member request; member pages never read these files (owner tools only: /admin/dota/capture.json).

Process safety on the near-limit web container (review e870e096): the worker and its pass child set oom_score_adj OOM_SCORE
(first in line for the kernel OOM killer, never the web process; children inherit it); the pass child adds `nice -n 5`
(effective nice 19) and a resident-size watcher (MAX_RSS_MB, polled every WATCH_S, inside the fit too). One worker per disk
(worker.lock), one pass at a time (pass.lock, so an orphaned pass blocks a duplicate), the worker exits when server.py is gone
and stops its child on the way out. The fit holds the learning cycle's own lock (learning.cycle.lock, server.py) while it
runs, so the two heavy children are never admitted together; a running learning cycle defers the fit (no failure). A fit
that dies (OOM kill, timeout kill, crash) leaves a 'running' marker that the next pass or the worker turns into a failure,
retried after FIT_RETRY_S doubling up to FIT_EVERY. lpf-1 (LoL) children are not locked against: they answer 'busy' with no
forecasts when locked out, so the Dota fit never holds their lock.

The worker loop (light, always on):
- capture: every new PrizePicks board the web process's own reader saved, and one Underdog read every UD_EVERY, appended to
  the line journal (dota_capture). Capture never waits on, or depends on, the database, the fit or identity.
- every PASS_EVERY it starts one short-lived child (`python -m dota_forecast_worker pass`), after a memory admission check:
  refit the existing engine when the bundle is older than FIT_EVERY (or the engine code changed), reload the DLTV maps when
  the cached copy is older than MAPS_EVERY, resolve identities (dota_identity), project every listed, matched, supported offer
  with the existing engine (dota_projection_candidate.project), and append frozen forecasts.
The fit holds ~400 MB for ~4 minutes (FACTS 2026-12-03 F, 6-month window); it runs only in that child, never in this loop.

Journal (DATA_DIR/dota/forecast/, SQLite, append-only via triggers): lines.db (dota_capture), aliases.db (dota_identity),
forecasts.db (forecasts + model artifacts). Caches (overwritten, not evidence): cache/maps.json.gz, cache/bundle_<id>.json.
Storage: no per-run source dumps (a digest only), one bundle file per artifact (current + previous kept), forecasts written only
when the identity is new or its inputs changed (rate-limited), compact bodies; past the soft budget bodies get slimmer and a
counter rises. Capture and forecasting never stop for storage.

Model version = dota_projection.VERSION + sha256 of the engine source files, the source of every other function that shapes a
stored number (dota_history.scope_numbers / norm_name; this module's to_record, to_fixture, compact, stat_supported) and the
fit settings (EVAL_PROTOCOL s6: a code or settings change starts a new cohort automatically). identity_version (sha256 of
dota_identity.py) is stored in each body beside it.
"""
import inspect
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import dota_capture as cap
import dota_fit_progress as fit_progress
import dota_offer_trace as trace

CAPTURE_EVERY = 60          # s: check for a new saved PrizePicks board (the web reader saves one every 2 min)
UD_EVERY = 300              # s: one Underdog read (dota_underdog.REFRESH)
PASS_EVERY = 300            # s: one forecast pass
PASS_TIMEOUT = 25 * 60      # s: a pass still running after this is stopped (counted). It was 30 min: see FIT_FRESH
PASS_WAIT = 10 * 60         # s: a pass waits this long for its turn behind another helper job (membudget.take_turn); then it may
                            # start beside it when there is clearly room, else the learning cycle ends for it
FIT_FRESH = 10 * 60         # s: a fit starts only this soon after a finished pass. Members stop seeing Dota estimates 2,400 s after the
                            # last one (esports_stale): 600 + a fit stopped at 1,500 + one worker turn + the next pass stay below that
FIT_EVERY = 6 * 3600        # s: refit the engine
FIT_RETRY_S = 30 * 60       # s: wait after a memory-refused fit; after a failed / killed one, doubling per failure up to FIT_EVERY
MAPS_EVERY = 30 * 60        # s: reload the DLTV maps (cached copy otherwise)
MAPS_MAX_AGE = 24 * 3600    # s: a cached copy older than this is not used
LISTED_MAX_AGE = 15 * 60    # s: an offer is current only when its platform's latest successful read is this young
GAP_S = 60 * 60             # s: at most one new forecast per identity per hour when its inputs changed ...
NEAR_GAP_S = 20 * 60        # ... every 20 minutes within NEAR_S of the start
NEAR_S = 2 * 3600
FORECAST_SOFT_BUDGET = 2 * 1024 ** 3
PASS_RESERVE_MB = 350       # membudget.worker_headroom reserve to start a projection pass (measured 271 MB peak, fresh process)
FIT_RESERVE_MB = 600        # ... and to fit (measured 433 MB peak on the live 6-month window, 4,451 maps)
MAX_RSS_MB = FIT_RESERVE_MB  # the pass child stops above this resident size (the most admission ever checked), last bundle kept
WATCH_S = 1.0               # s: the pass child's resident-size poll (also during the fit)
WATCH_EXIT = 71             # the pass child's exit code when the watcher stops it
PASS_FAILED = 72            # handled pass failure, distinct from a memory stop or crash
PRESSURE_EXIT = 73          # external pressure under our own cap, retry like a refused admission
OOM_SCORE = 1000            # oom_score_adj of the worker and its pass child (LoL worker 900, lpf-1 child 1000)
MAP_ROWS_LIMIT = 90000
FIT_SETTINGS = {'window_days': 183, 'alpha': 20.0, 'map_rows_limit': MAP_ROWS_LIMIT, 'timing': 'timed_maps',
                'holdout': 'evaluate(): chronological 70/30 series split, residuals from holdout series only',
                'hero': 'pre-draft (confirmed heroes stripped before features)'}
ENGINE_FILES = ('dota_projection.py', 'dota_projection_fit.py', 'dota_projection_team.py', 'dota_projection_candidate.py',
                'dota_projection_data.py', 'dota_projection_job.py')     # timed_maps (job) shapes the fit and History
NOT_CONSUMED = ['patch (game_meta)', 'odds / prematch odds', 'DLTV 10:00 gold lead and kills', 'draft', 'rankings', 'event tier',
                'confirmed hero', 'lineup stand-in flag (recorded, not a model input)']
BASE = Path(__file__).resolve().parent


def enabled():
    return cap.enabled()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _ts(value):
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)


NUMBER_FUNCTIONS = (('dota_history', 'scope_numbers'), ('dota_history', 'norm_name'), ('dota_forecast_worker', 'to_record'),
                    ('dota_forecast_worker', 'to_fixture'), ('dota_forecast_worker', 'compact'),
                    ('dota_forecast_worker', 'stat_supported'))


def _source(module, name):
    """Source text of module.name (this module's own functions from globals(): the same text under `python -m`)."""
    import importlib
    fn = globals()[name] if module == 'dota_forecast_worker' else getattr(importlib.import_module(module), name)
    try:
        return inspect.getsource(fn)
    except (OSError, TypeError):
        return repr(fn)


def model_version():
    h = hashlib.sha256()
    for name in ENGINE_FILES:
        h.update(name.encode())
        h.update((BASE / name).read_bytes().replace(b'\r\n', b'\n'))
    for module, name in NUMBER_FUNCTIONS:          # functions outside the engine files that set a stored number
        h.update(f'{module}.{name}'.encode())
        h.update(_source(module, name).replace('\r\n', '\n').encode())
    h.update(json.dumps(FIT_SETTINGS, sort_keys=True).encode())
    from dota_projection import VERSION
    return f'{VERSION}+{h.hexdigest()[:12]}'


def identity_version():
    return 'id-' + hashlib.sha256((BASE / 'dota_identity.py').read_bytes().replace(b'\r\n', b'\n')).hexdigest()[:12]


def rss_mb():
    try:
        with open('/proc/self/status') as f:
            vals = dict(l.split(':', 1) for l in f if ':' in l)
        return round(int(vals['VmRSS'].split()[0]) / 1024, 1), round(int(vals['VmHWM'].split()[0]) / 1024, 1)
    except (OSError, KeyError, ValueError):
        try:
            import psutil
            m = psutil.Process().memory_info()
            return round(m.rss / 1e6, 1), round(getattr(m, 'peak_wset', m.rss) / 1e6, 1)
        except Exception:
            return None, None


def _write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f'.{os.getpid()}.part')
    # A large map export or residual bundle must not coexist with a list of
    # every JSON token plus the joined string in the memory-limited child.
    try:
        with tmp.open('w', encoding='utf-8') as out:
            json.dump(doc, out, indent=1, sort_keys=True, default=str)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------------------ process safety

def try_lock(path):
    """Non-blocking exclusive OS file lock (server._learning_os_lock's pattern: flock on POSIX, msvcrt on Windows).
    -> the open file (closing it releases the lock, as does the process ending) or None when another holder has it."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, 'a+b')
    except OSError:
        return None
    try:
        if os.name == 'nt':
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


def unlock(fh):
    if fh is None:
        return
    try:
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    finally:
        fh.close()


def heavy_lock_path():
    """The learning cycle's own OS lock (server._learning_os_lock): held by the Dota fit, so learning and the fit never run
    together. DOTA_HEAVY_LOCK overrides the path (tests)."""
    if os.environ.get('DOTA_HEAVY_LOCK'):
        return Path(os.environ['DOTA_HEAVY_LOCK'])
    import learning
    return Path(learning.DB_PATH).with_name('learning.cycle.lock')


def prefer_oom_kill(path='/proc/self/oom_score_adj', score=None):
    """First in line for the kernel OOM killer (lol/center/worker._prefer_oom_kill): if the container reaches its limit the
    kernel ends this process, not the web process members are on. An unprivileged process may raise its own score; children
    inherit it. Called only from the process entry (never inside pytest). No-op off Linux -> False."""
    try:
        with open(path, 'w') as f:
            f.write(str(OOM_SCORE if score is None else score))
        return True
    except OSError:
        return False


def watch_once(rss=None, exit=os._exit):
    """Stop the pass child above its RSS cap or under container pressure.
    Only the former counts as another fit failure. -> True when it stopped."""
    now_rss, peak = (rss or rss_mb)()
    stopping = now_rss is not None and now_rss > MAX_RSS_MB
    pressure = {}
    if not stopping:
        try:
            import membudget
            m = membudget.process_memory()
            if membudget.must_yield(m):
                pressure = {'reason': 'container_pressure', 'pid': os.getpid(), 'held_mb': membudget.held_mb(m),
                            'limit_mb': m['container_limit_mb']}
                stopping = True
        except Exception:
            pass                            # an unreadable cgroup never disables the hard RSS watchdog
    sample = fit_progress.observe(now_rss, peak, stopping)
    if stopping:
        try:
            _write_json(cap.journal_dir() / 'pass_watch.json', {'at': now_iso(), 'rss_mb': now_rss,
                                                                'cap_mb': MAX_RSS_MB, **sample, **pressure})
        except Exception:
            pass
        exit(PRESSURE_EXIT if pressure else WATCH_EXIT)
        return True
    return False


def start_watch():
    """The pass child's watcher thread (process entry only): polls every WATCH_S, also while the fit runs."""
    import threading

    def loop():
        while not watch_once():
            time.sleep(WATCH_S)
    threading.Thread(target=loop, daemon=True, name='dota-rss-watch').start()


def _child_env():
    env = dict(os.environ)
    env.setdefault('MALLOC_ARENA_MAX', '2')          # fewer glibc arenas: freed memory goes back (LoL worker / sports jobs)
    return env


# ------------------------------------------------------------------------------------------------------------ fit marker

def _fit_state_path():
    return cache_dir() / 'fit_state.json'


def fit_state():
    """{'state': 'running'|'failed'|'ok', 'failures', ...}; the old {'failed_at', 'reason'} form reads as one failure."""
    fs = _read_json(_fit_state_path()) or {}
    if fs and 'state' not in fs:
        fs = {'state': 'failed', 'failures': 1, 'failed_at': fs.get('failed_at', 0), 'reason': fs.get('reason')}
    return fs


def fit_backoff_s(failures):
    return min(FIT_EVERY, FIT_RETRY_S * 2 ** max(0, int(failures) - 1))


def _pressure_stop(fs):
    """The supervisor may exit before collecting exit 73. Require this fit's own stop receipt."""
    try:
        from membudget import STOP_SHARE
        with (cap.journal_dir() / 'pass_watch.json').open('rb') as reader:
            data = reader.read(2049)
        if len(data) > 2048:
            return False
        stop = json.loads(data)
        started, pid = fs['started_at'], fs['pid']
        rss, held, limit = stop['rss_mb'], stop['held_mb'], stop['limit_mb']
        at = datetime.fromisoformat(stop['at'])
        return (stop['reason'] == 'container_pressure' and type(pid) is int and pid > 0
                and type(stop['pid']) is int and stop['pid'] == pid and stop['fit_started_at'] == started
                and all(type(n) in (int, float) and 0 < n < float('inf') for n in (started, rss, held, limit))
                and at.tzinfo is not None and started <= at.timestamp() <= time.time()
                and rss <= stop['cap_mb'] == MAX_RSS_MB and held > limit * STOP_SHARE)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False


def _mark_fit_interrupted(reason):
    """Count interruptions of a running fit. Only a proven pressure deferral uses the fixed retry."""
    fs = fit_state()
    if fs.get('state') != 'running':
        return False
    pressure = reason == f'pass_exit_{PRESSURE_EXIT}' or (reason == 'interrupted' and _pressure_stop(fs))
    if pressure:
        reason = 'memory_admission'
    _write_json(_fit_state_path(), {'state': 'failed', 'failures': int(fs.get('failures') or 0) + (0 if pressure else 1),
                                    'failed_at': time.time(),
                                    'started_at': fs.get('started_at'), 'reason': reason, 'version': fs.get('version')})
    fit_progress.interrupted(cap.journal_dir(), fs.get('started_at'), reason, _write_json, WATCH_EXIT)
    return True


# ------------------------------------------------------------------------------------------------------------ capture

def _empty_capture(con, now):
    """Use the two latest journal headers only. A failed or uncertain read stays urgent."""
    empty = cap.digest([])
    for platform in ('prizepicks', 'underdog'):
        row = con.execute('SELECT observed_at,state,n,set_digest FROM reads WHERE platform=? ORDER BY id DESC LIMIT 1',
                          (platform,)).fetchone()
        if not row or row[1:] != ('ok', 0, empty):
            return False
        try:
            seen = datetime.fromisoformat(row[0].replace('Z', '+00:00'))
            if seen.tzinfo is None or not 0 <= now - seen.timestamp() < LISTED_MAX_AGE:
                return False
        except (TypeError, AttributeError, ValueError, OverflowError, OSError):
            return False
    return True


class Capture:
    """The worker's capture state: last PrizePicks board captured, last Underdog read, last listed-set digests."""

    def __init__(self):
        self.pp_seen = None
        self.ud_at = 0.0
        self.errors = Counter()
        self.last_error = None
        self.written = Counter()

    def pp_board(self):
        import dota_pp_direct
        if dota_pp_direct.enabled():
            return dota_pp_direct.load_saved(dota_pp_direct.KEEP_S)
        import dota_history
        con = cap.ro_connect()
        try:
            with con.cursor() as c:
                c.execute("SELECT value FROM dota.scraper_state WHERE key='prizepicks_board_v1'")
                row = c.fetchone()
        finally:
            con.close()
        try:
            return dota_history.unpack_board(row[0] if row else None, datetime.now(timezone.utc), dota_pp_direct.KEEP_S)
        except ValueError:
            return None

    def once(self, now=None):
        now = time.time() if now is None else now
        con = cap.lines_db()
        saved = None
        try:
            try:
                saved = self.pp_board()
                if saved and saved[1] != self.pp_seen:
                    states = cap.extract_pp(saved[0], now)
                    n, _ = cap.record_read(con, 'prizepicks', saved[1], states, prev_digest=cap.last_digest(con, 'prizepicks'))
                    self.written['prizepicks'] += n
                    self.pp_seen = saved[1]
            except Exception as e:          # an outage row (never a withdrawal); Underdog is still read below
                self.errors['prizepicks'] += 1
                self.last_error = cap.safe_error(e)
                cap.record_read(con, 'prizepicks', now_iso(), [], state='failed', error=type(e).__name__)
            import dota_underdog
            if dota_underdog.enabled() and now - self.ud_at >= UD_EVERY:
                self.ud_at = now
                seen = dota_underdog.stamp(time.time())
                try:
                    body = dota_underdog._fetch()
                    states = cap.extract_ud(body, seen, time.time())
                    n, digest = cap.record_read(con, 'underdog', seen, states, state=cap.read_state(con, 'underdog', states),
                                           prev_digest=cap.last_digest(con, 'underdog'))
                    self.written['underdog'] += n
                    dota_underdog.remember(body if digest else None, seen)
                except Exception as e:      # an outage row: never read as a withdrawal
                    self.errors['underdog'] += 1
                    self.last_error = cap.safe_error(e)
                    cap.record_read(con, 'underdog', seen, [], state='failed', error=type(e).__name__)
            return bool(saved and dota_underdog.enabled() and _empty_capture(con, time.time()))
        finally:
            con.close()


# ------------------------------------------------------------------------------------------------------------ forecast pass

FORECAST_SCHEMA = '''
CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY, identity_key TEXT NOT NULL, inputs_digest TEXT NOT NULL,
    made_at TEXT NOT NULL, start_utc TEXT NOT NULL, platform TEXT NOT NULL, offer_id TEXT NOT NULL, revision TEXT NOT NULL,
    stat TEXT NOT NULL, scope TEXT NOT NULL, line REAL NOT NULL, model_version TEXT NOT NULL, artifact_id TEXT NOT NULL,
    series_id TEXT, dltv_player_id TEXT, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS forecasts_identity ON forecasts(identity_key, made_at);
CREATE INDEX IF NOT EXISTS forecasts_start ON forecasts(start_utc);
CREATE TABLE IF NOT EXISTS models(artifact_id TEXT PRIMARY KEY, model_version TEXT NOT NULL, fit_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS card_facts(forecast_id TEXT PRIMARY KEY, made_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS forecasts_offer ON forecasts(platform, offer_id, revision, made_at);
CREATE TABLE IF NOT EXISTS withdrawals(id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, offer_id TEXT NOT NULL,
    revision TEXT NOT NULL, start_utc TEXT NOT NULL, at TEXT NOT NULL, reason TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS withdrawals_offer ON withdrawals(platform, offer_id, revision, at);
CREATE INDEX IF NOT EXISTS withdrawals_start ON withdrawals(start_utc);
''' + cap.APPEND_ONLY.format(t='forecasts') + cap.APPEND_ONLY.format(t='models') + cap.APPEND_ONLY.format(t='card_facts') \
  + cap.APPEND_ONLY.format(t='withdrawals')


def forecasts_db():
    return cap.connect('forecasts.db', FORECAST_SCHEMA)


def cache_dir():
    d = cap.journal_dir() / 'cache'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cached_maps(path):
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return None


def load_maps_cached(force=False, read=None):
    """(maps, read_at, from_cache). DB read (read-only session) when the cache is older than MAPS_EVERY or force."""
    path = cache_dir() / 'maps.json.gz'
    # A forced refresh never needs the previous export on success. Avoid
    # inflating it alongside both large result sets in read_maps().
    # The ordinary bounded fit starts with only one map export in memory.
    # A caller can still opt out of just this optimization, or of the whole fit change.
    defer_cache = force and os.environ.get("SCOUT_DOTA_FIT_REUSE",
                                             os.environ.get("SCOUT_DOTA_FIT_BOUNDED", "1")) == "1"
    cached = None if defer_cache else _cached_maps(path)
    age = time.time() - _ts(cached['read_at']).timestamp() if cached else None
    if cached and not force and age < MAPS_EVERY:
        return cached['maps'], cached['read_at'], True
    try:
        maps = (read or read_maps)()
    except Exception as exc:
        if defer_cache:
            if isinstance(exc, MemoryError):
                raise
            # An export traceback can own both SQL result sets. Release its
            # completed frames before opening the compressed fallback.
            traceback.clear_frames(exc.__traceback__)
            backup = _cached_maps(path)
            if isinstance(backup, dict) and isinstance(backup.get('maps'), list):
                try:
                    age = time.time() - _ts(backup['read_at']).timestamp()
                except (ValueError, KeyError, TypeError, OverflowError, OSError):
                    age = None
                if age is not None and 0 <= age < MAPS_MAX_AGE:
                    return backup['maps'], backup['read_at'], True
        if cached and age < MAPS_MAX_AGE:
            return cached['maps'], cached['read_at'], True
        raise
    read_at = now_iso()
    tmp = path.with_name(path.name + f'.{os.getpid()}.part')
    with gzip.open(tmp, 'wt', encoding='utf-8') as f:
        json.dump({'read_at': read_at, 'maps': maps}, f)
    os.replace(tmp, path)
    return maps, read_at, False


def read_maps(*, status=None):
    """The engine's own 6-month export (dota_projection_data.export_maps) over a forced read-only session."""
    from psycopg2.extras import DictCursor, RealDictCursor
    from dota_projection_data import export_maps
    # Both SQL results coexist while lanes are attached. DictCursor shares
    # one column index per result instead of allocating a mapping per row.
    # The exporter reads named fields and builds independent plain dicts.
    compact_rows = os.environ.get("SCOUT_DOTA_ROW_INDEX",
                                  os.environ.get("SCOUT_DOTA_FIT_BOUNDED", "1")) == "1"
    con = cap.ro_connect()
    try:
        with con.cursor(cursor_factory=DictCursor if compact_rows else RealDictCursor) as cur:
            maps = export_maps(cur, MAP_ROWS_LIMIT)
            if status is not None:
                try:
                    from forecast_feedback import dota_postgame
                    observed = dota_postgame.observe(cur, cap.journal_dir(), maps)
                    if observed:
                        status["postgame_trials"] = observed
                except Exception as exc:
                    status["postgame_trials"] = {"error": type(exc).__name__}
            return maps
    finally:
        con.close()


def load_bundle():
    pointer = _read_json(cache_dir() / 'bundle_current.json')
    if not pointer:
        return None
    bundle = _read_json(cache_dir() / pointer['file'])
    if not bundle or bundle.get('artifact', {}).get('id') != pointer['artifact_id']:
        return None
    bundle['fit_at'] = pointer['fit_at']
    return bundle


def fit_bundle(maps, version, *, timing=None):
    """The job path's fit (dota_projection_job.timed_maps + training_examples + evaluate). evaluate() gets an empty line list,
    so its line report scores nothing (no synthetic lines) - only the artifact and the holdout residuals are used here."""
    from dota_projection import training_examples, digest
    from dota_projection_fit import evaluate
    from dota_projection_job import timed_maps, verified_share
    selected, verified = timed_maps(maps)
    fit_progress.stage("examples", len(selected))
    make_examples = training_examples
    if os.environ.get("SCOUT_DOTA_FIT_BOUNDED", "1") == "1":
        try:
            import dota_fit_bounded
        except ImportError:
            pass  # changed engine imports also require the canonical path
        else:
            if dota_fit_bounded.matches(training_examples):
                make_examples = dota_fit_bounded.bounded_examples
    bounded = make_examples is not training_examples
    started = time.monotonic()
    examples = make_examples(selected)
    del selected
    if not bounded and os.environ.get("SCOUT_DOTA_FIT_REUSE") == "1":
        from dota_fit_reuse import share
        share(examples)
    if timing is not None:
        timing.update(bounded_examples=bounded, examples_s=round(time.monotonic() - started, 1),
                      fit_speed=bounded and dota_fit_bounded.speed_history() is not None)
    count = len(examples)
    if bounded and os.environ.get("SCOUT_DOTA_FIT_HOLDOUT", "1") == "1":
        try:
            import dota_fit_holdout
        except ImportError:
            pass  # A changed evaluator still has the canonical path.
        else:
            if dota_fit_holdout.enabled(count, evaluate):
                evaluate = dota_fit_holdout.evaluate_owned
                if timing is not None:
                    timing["packed_holdout"] = True
    fit_progress.stage("evaluate", count)
    artifact, residuals, report = evaluate(examples, [])
    fit_progress.stage("assemble", len(residuals))
    artifact['timing_verified'] = verified
    artifact['timing_verified_share'] = verified_share(maps)
    artifact['id'] = digest({k: v for k, v in artifact.items() if k != 'id'})
    return {'artifact': artifact, 'residuals': residuals, 'model_version': version,
            'report': {k: report[k] for k in ('train_series', 'test_series', 'boundary', 'metrics')},
            'examples': count, 'residuals_digest': digest(residuals)}


def save_bundle(bundle, fit_at, con, timing):
    d = cache_dir()
    aid = bundle['artifact']['id']
    name = f'bundle_{aid[:24]}.json'
    _write_json(d / name, {k: v for k, v in bundle.items() if k != 'fit_at'})
    prev = _read_json(d / 'bundle_current.json')
    _write_json(d / 'bundle_current.json', {'artifact_id': aid, 'file': name, 'fit_at': fit_at,
                                            'model_version': bundle['model_version']})
    keep = {name, prev['file'] if prev else None}
    for p in d.glob('bundle_*.json'):
        if p.name not in keep and p.name != 'bundle_current.json':
            try:
                p.unlink()                  # cache files only; the artifact itself stays in forecasts.db models
            except OSError:
                pass
    art = {k: v for k, v in bundle['artifact'].items()}
    body = {'artifact': art, 'model_version': bundle['model_version'], 'report': bundle['report'], 'examples': bundle['examples'],
            'residuals_digest': bundle['residuals_digest'], 'residual_rows': len(bundle['residuals']), 'fit': timing,
            'fit_settings': FIT_SETTINGS}
    with con:
        con.execute('INSERT OR IGNORE INTO models VALUES(?,?,?,?)', (aid, bundle['model_version'], fit_at,
                                                                     json.dumps(body, sort_keys=True, default=str)))


def stat_supported(stat):
    from dota_projection_candidate import stat_key
    return stat_key(stat) is not None


def to_record(state, resolution):
    """A board-shaped record for project(): the captured state, and the DLTV player the identity chain proved."""
    sides = state['sides']
    return {'sport': 'dota', 'key': '|'.join([state['event_id'], state['player_id'], state['stat'], state['scope'], str(state['line'])]),
            'event': {'id': state['event_id'], 'start_utc': state['start_utc'], 'teams': state.get('teams')},
            'player': {'id': state['player_id'], 'name': state['player'], 'team': state['team'],
                       'source_id': str(resolution['dltv_player_id'])},
            'market': {'stat': state['stat'], 'period': state['scope']},
            'offer': {'platform': state['platform'], 'offer_id': state['offer_key'], 'platform_offer_id': state['offer_id'],
                      'revision': state['revision'], 'line': state['line'], 'seen_at': state.get('listed_at'),
                      'over': {'offered': sides['over']['offered']}, 'under': {'offered': sides['under']['offered']}}}


def to_fixture(f):
    return {'series_id': f['series_id'], 'started_at': f['started_at'], 'observed_at': f['observed_at'],
            'best_of': f['best_of'], 'players': [{k: p[k] for k in ('player_id', 'nickname', 'team_id', 'role')} for p in f['players']]}


def _pregame(state, fixture, at):
    """Both scheduled starts and any reported actual start close the window."""
    return (at < _ts(state['start_utc']) and at < _ts(fixture['started_at'])
            and (fixture.get('series_started_at') is None or at < _ts(fixture['series_started_at'])))


def _model_fixture(state, resolution):
    """Use a verified reschedule only in the model copy. The receipt keeps both clocks."""
    import dota_identity
    fixture = resolution['fixture']
    model = to_fixture(fixture)
    if fixture.get('moved_start'):
        players = [p for p in model['players'] if p['player_id'] == resolution.get('dltv_player_id')]
        if (resolution.get('status') != 'matched' or resolution.get('event_basis') != 'stable_event_id_alias'
                or not dota_identity.platform_event_key(state) or resolution.get('series_id') != fixture['series_id']
                or resolution.get('platform_player_key') != dota_identity.platform_player_key(state)
                or len(players) != 1 or players[0]['team_id'] != resolution.get('dltv_team_id')
                or abs((_ts(state['start_utc']) - _ts(fixture['started_at'])).total_seconds()) > dota_identity.MOVED_START_S):
            raise ValueError('unverified reschedule')
        model['started_at'] = state['start_utc']
    return model


def provenance(forecast, state, resolution, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at):
    """Per-input availability. The live proof is the read time (each source read before made_at); the stored row times say
    how well each row's own availability is established (first_seen_at verified vs reconstructed from the match end)."""
    pid = str(resolution['dltv_player_id'])
    ids = forecast['facts'].get('input_map_ids') or []
    rows = [maps_by_id[m] for m in ids if m in maps_by_id]
    verified = sum(bool(g.get('timing_verified')) for g in rows)
    avail = [max(_ts(g['ended_at']), _ts(g['observed_at'])) for g in rows]
    lanes = [g.get('lanes_available') for g in rows if str(pid) in {str(k) for k in (g.get('lanes') or {})} and g.get('lanes_available')]
    return {
        'offer': {'state_id': state['state_id'], 'first_seen_at': state['first_seen_at'], 'listed_at': state['listed_at'],
                  'source': {'prizepicks': "grader's PrizePicks partner-API board (dota_pp_direct snapshot)",
                             'underdog': 'Underdog public feed read by this worker'}.get(state['platform'])},
        'player_history': {'maps': len(ids), 'latest_available_at': max(avail).isoformat() if avail else None,
                           'first_seen_at_verified': verified, 'reconstructed_from_match_end_unverified': len(rows) - verified,
                           'source_read_at': maps_read_at, 'rule': 'History.before: available < made_at, 183 days'},
        'lanes': {'player_lane_maps': len(lanes), 'latest_fetched_at': max(lanes) if lanes else None,
                  'rule': 'game_player_lanes.fetched_at < made_at (own availability per field; 10:00 chart columns not read)'},
        'roster': {'source': fixture.get('roster_source'), 'available_at': fixture['observed_at'], 'basis': fixture.get('roster_basis'),
                   'source_read_at': fixtures_read_at,
                   'stand_ins': sorted(str(p['player_id']) for p in fixture['players'] if p.get('stand_in'))},
        'model': {'artifact_id': bundle['artifact']['id'], 'trained_through': bundle['artifact']['trained_through'],
                  'fit_at': bundle.get('fit_at'), 'model_version': bundle['model_version']},
        'hero': 'pre_draft_expectation (no hero is consumed; confirmed drafts are not read)',
        'not_consumed': NOT_CONSUMED,
        'all_inputs_before_made_at': bool(all(a < _ts(made_at) for a in avail) and _ts(fixture['observed_at']) <= _ts(made_at)
                                          and all(_ts(x) < _ts(made_at) for x in lanes)
                                          and _ts(maps_read_at) <= _ts(made_at) and _ts(state['listed_at']) <= _ts(made_at)),
    }


def compact(forecast, state, resolution, fixture, prov, bundle, slim=False):
    """The frozen forecast body: identity (owner addendum e), probabilities (push and void separate, offered sides only),
    the inputs the artifact actually consumed, provenance. Never a letter, a stake or a pick."""
    from dota_projection import digest
    keys = set(bundle['artifact']['keys'])
    facts = forecast['facts']
    values = {k: v for k, v in facts['values'].items() if k in keys}
    sides = [s for s in ('over', 'under') if state['sides'][s]['offered']]
    decided = forecast['p_over'] + forecast['p_under']
    identity = {'platform': state['platform'], 'offer_id': state['offer_id'], 'offer_key': state['offer_key'],
                'revision': state['revision'], 'player_id': state['player_id'], 'platform_player_key': resolution['platform_player_key'],
                'event_id': state['event_id'], 'stat': state['stat'], 'scope': state['scope'], 'line': state['line'],
                'model_version': bundle['model_version'], 'artifact_id': bundle['artifact']['id']}
    team = facts.get('team_layer') or {}
    team = {k: team[k] for k in ('means', 'size', 'forecast', 'unavailable') if k in team}
    inputs = {'values': values, 'team_layer': team,
              'c1_basis': {k: facts['values'].get(k) for k in ('recent_kills', 'recent_assists', 'recent_deaths', 'sample_maps')},
              'lineup': sorted([str(p['player_id']), str(p['team_id']), p.get('role')] for p in fixture['players']),
              'input_map_ids': facts.get('input_map_ids') or [], 'void_basis': forecast.get('void_basis')}
    inputs_digest = digest(inputs)
    doc = {'kind': 'dota_prematch_forecast_v1', 'identity': identity, 'identity_key': digest(identity), 'made_at': forecast['made_at'],
           'start_utc': state['start_utc'],
           'dltv': {'series_id': fixture['series_id'], 'series_start': fixture['started_at'], 'player_id': resolution['dltv_player_id'],
                    'team_id': resolution['dltv_team_id'], 'tier': resolution.get('tier'), 'team_basis': resolution.get('team_basis'),
                    'match': resolution.get('reason'), 'stand_in': resolution.get('stand_in')},
           'offered_sides': sides,
           'p_over': forecast['p_over'], 'p_under': forecast['p_under'], 'p_push': forecast['p_push'],
           'probabilities': 'conditional_on_all_scoped_maps_played', 'p_void': forecast.get('p_void'),
           'side_chance': {s: (forecast['p_' + s] / decided if decided > 0 else None) for s in sides},
           'projection': forecast['projection'], 'median': forecast.get('median'), 'range80': forecast.get('range80'),
           'base_projection': forecast.get('base_projection'), 'residual_series': forecast.get('residual_series'),
           'residual_pool': forecast.get('residual_pool'), 'residual_kind': forecast.get('residual_kind'),
           'inputs_digest': inputs_digest, 'provenance': prov, 'identity_version': identity_version(), 'release_allowed': False}
    if not slim:
        doc['inputs'] = inputs
        doc['lane_matchup'] = {k: facts['lane_matchup'].get(k) for k in ('lane', 'opposing_lane', 'basis')}
    doc['id'] = digest(doc)
    return doc


LANE_KEYS = ('pred_lane_gold_diff10', 'pred_lane_xp_diff10', 'player_lane_strength_gold', 'opponent_lane_strength_gold',
             'player_lane_strength_xp', 'opponent_lane_strength_xp', 'player_expected_lane_rate', 'lane_h2h_games')


def card_facts(forecast, bundle):
    """Display facts for the member card, saved BESIDE a written forecast (table card_facts, keyed by the forecast id). Never an
    input, never part of the forecast body, its digest or model_version: the expected lane pairing named from the
    identity-checked fixture (roles; no draft), the engine's predicted 10:00 lane differences and the player's past lane results
    (History.lane_features: lane rows available before made_at only), and which of those lane keys the artifact consumed (a key
    it did not consume is shown as context, never as a reason)."""
    facts = forecast.get('facts') or {}
    lane = facts.get('lane_matchup') or {}
    lf = facts.get('lane_forecast') or {}
    me = str(forecast.get('source_player_id'))
    keys = set(bundle['artifact']['keys'])

    def who(ps):
        return [{'nickname': p.get('nickname'), 'role': p.get('role')} for p in ps or [] if str(p.get('player_id')) != me]
    return {'kind': 'dota_card_facts_v1', 'made_at': forecast['made_at'],
            'lane': {'lane': lane.get('lane'), 'opposing_lane': lane.get('opposing_lane'), 'basis': lane.get('basis'),
                     'partners': who(lane.get('allies')), 'opponents': who(lane.get('opponents'))},
            'lane_forecast': {k: lf.get(k) for k in ('pred_gold_diff10', 'sd_gold_diff10', 'pred_xp_diff10', 'sd_xp_diff10',
                                                     'own_gold_samples', 'opponent_gold_samples', 'h2h_games')},
            'past_lanes': list(lf.get('past') or [])[:5],
            'consumed': {k: k in keys for k in LANE_KEYS}}


def write_card_facts(con, doc, forecast, bundle):
    """Append the card facts of a forecast just written (a failure here never touches the forecast row)."""
    body = json.dumps(card_facts(forecast, bundle), sort_keys=True, allow_nan=False, default=str)
    with con:
        con.execute('INSERT OR IGNORE INTO card_facts VALUES(?,?,?)', (doc['id'], doc['made_at'], body))


def _lineup(body):
    return ((body or {}).get('inputs') or {}).get('lineup')


def write_forecast(con, doc, now=None):
    """Append unless the identity already has a forecast with the same inputs and start, or one younger than its gap. A changed
    lineup, a moved start or a withdrawn newest forecast is never held (the shown forecast would describe another roster or the
    old schedule, or nothing would be shown). -> reason / 'written'."""
    now = time.time() if now is None else now
    row = con.execute('SELECT id,made_at,inputs_digest,start_utc FROM forecasts WHERE identity_key=? ORDER BY made_at DESC LIMIT 1',
                      (doc['identity_key'],)).fetchone()
    moved = bool(row) and row[3] != doc['start_utc']
    if row and not moved:
        # the newest forecast was withdrawn from the display after it was made: the offer is forecast again now (not 'unchanged')
        i = doc['identity']
        mark = con.execute('SELECT max(at) FROM withdrawals WHERE platform=? AND offer_id=? AND revision=?',
                           (i['platform'], str(i['offer_id']), i['revision'])).fetchone()[0]
        moved = bool(mark) and _ts(mark) >= _ts(row[1])
    if row and row[2] == doc['inputs_digest'] and not moved:
        return 'unchanged'
    gap = NEAR_GAP_S if _ts(doc['start_utc']).timestamp() - now <= NEAR_S else GAP_S
    if row and now - _ts(row[1]).timestamp() < gap and not moved:
        prev = con.execute('SELECT body FROM forecasts WHERE id=?', (row[0],)).fetchone()
        old, new = _lineup(json.loads(prev[0]) if prev else None), _lineup(doc)
        if old is None or new is None or old == new:
            return 'recent'
    i = doc['identity']
    with con:
        con.execute('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (doc['id'], doc['identity_key'], doc['inputs_digest'], doc['made_at'], doc['start_utc'], i['platform'],
                     i['offer_id'], i['revision'], i['stat'], i['scope'], float(i['line']), i['model_version'], i['artifact_id'],
                     str(doc['dltv']['series_id']), str(doc['dltv']['player_id']), json.dumps(doc, sort_keys=True, allow_nan=False)))
    return 'written'


def withdraw(con, state, reason, at=None):
    """An append-only 'withdrawn' mark for an offer revision this pass no longer forecasts although an earlier pass did (identity
    no longer proven, an input after made_at, an engine refusal). The member display hides every forecast of that revision made
    before the mark; the forecasts themselves stay frozen for the release evaluation. One mark per forecast: none is written
    when the newest forecast is already older than the newest mark. -> True when written."""
    key = (state['platform'], str(state['offer_id']), state['revision'])
    last = con.execute('SELECT max(made_at) FROM forecasts WHERE platform=? AND offer_id=? AND revision=?', key).fetchone()[0]
    if not last:
        return False
    mark = con.execute('SELECT max(at) FROM withdrawals WHERE platform=? AND offer_id=? AND revision=?', key).fetchone()[0]
    if mark and _ts(mark) >= _ts(last):
        return False
    at = at or now_iso()
    with con:
        con.execute('INSERT INTO withdrawals(platform,offer_id,revision,start_utc,at,reason) VALUES(?,?,?,?,?,?)',
                    (*key, state['start_utc'], at, str(reason)[:80]))
    return True


def admission(reserve):
    import membudget
    return membudget.worker_headroom(membudget.process_memory(), reserve_mb=reserve)


def pass_ok_at(st, prev):
    """es-stale-1211: the time of the last SUCCESSFUL pass (finished, neither failed nor refused), carried unchanged across failed /
    refused passes - finished_at is stamped on those too, so it is not a success time. A pass killed by PASS_TIMEOUT writes nothing,
    so the carried time stays. The member display stops using forecasts once this is too old (dota_estimates / esports_stale)."""
    if not st.get('failed') and not st.get('refused'):
        return st.get('finished_at')
    prev = prev if isinstance(prev, dict) else {}
    if 'ok_at' in prev:
        return prev.get('ok_at')
    # a status written before ok_at existed: its finished_at was a success only when it neither failed nor was refused
    return prev.get('finished_at') if prev.get('finished_at') and not prev.get('failed') and not prev.get('refused') else None


def pass_ok_at_by_platform(st, prev):
    """audit-1215 #19: per platform, the time of the last successful pass that actually listed that platform (its latest read was
    fresh: read_at set). A platform this pass did not see, and every platform on a failed / refused pass, keeps its earlier time."""
    prev = prev if isinstance(prev, dict) else {}
    if isinstance(prev.get('ok_at_by_platform'), dict):
        out = dict(prev['ok_at_by_platform'])
    else:                       # a status from before this clock: its success time was the clock of both platforms
        was = pass_ok_at({'failed': 'seed'}, prev)
        out = {p: was for p in ('prizepicks', 'underdog')} if was else {}
    if not st.get('failed') and not st.get('refused'):
        for platform, seen in (st.get('listed') or {}).items():
            if isinstance(seen, dict) and seen.get('read_at'):
                out[platform] = st.get('finished_at')
    return out


def run_pass(read_maps_fn=None, read_fixtures_fn=None, now_fn=None, read_lh_fn=None):
    """One forecast pass (the child process). Returns the pass status (also written to pass_status.json). Holds pass.lock for
    its whole run: a second pass (an orphan left by a restarted worker, or a duplicate) is refused, never run beside it."""
    t0 = time.time()
    st = {'started_at': now_iso(), 'excluded': Counter(), 'written': 0, 'skipped': Counter(), 'errors': Counter(),
          'model_version': None}
    lock = try_lock(cap.journal_dir() / 'pass.lock')
    if lock is None:
        st['refused'] = 'pass_running'
        return json.loads(json.dumps(st, default=lambda x: dict(x) if isinstance(x, Counter) else str(x)))
    try:
        # holding pass.lock no other pass runs, so a 'running' fit marker is a fit that died: one more failure, backoff
        if _mark_fit_interrupted('interrupted'):
            st['fit_interrupted_before'] = True
        try:
            _run_pass(st, read_maps_fn, read_fixtures_fn, now_fn, read_lh_fn)
        except Exception as e:
            st['failed'] = cap.safe_error(e)
            st['errors'][type(e).__name__] += 1
        st['wall_s'] = round(time.time() - t0, 1)
        st['rss_mb'], st['peak_rss_mb'] = rss_mb()
        st['finished_at'] = now_iso()
        prev = _read_json(cap.journal_dir() / 'pass_status.json')
        st['ok_at'] = pass_ok_at(st, prev)
        st['ok_at_by_platform'] = pass_ok_at_by_platform(st, prev)
        trace.finish(st, cap.journal_dir(), _write_json)
        st = json.loads(json.dumps(st, default=lambda x: dict(x) if isinstance(x, Counter) else str(x)))
        _write_json(cap.journal_dir() / 'pass_status.json', st)
        return st
    finally:
        unlock(lock)


_CHILD = {'on': False}          # set by entry(): the resident-size guard stops only the real pass child, never pytest


def _guard(st, step):
    rss, peak = rss_mb()
    st.setdefault('memory', {})[step] = {'rss_mb': rss, 'peak_rss_mb': peak}
    if _CHILD['on'] and rss is not None and rss > MAX_RSS_MB:
        raise MemoryError(f'resident {rss} MB above {MAX_RSS_MB} MB after {step}')


def _listed(st, now_fn):
    """The offers both platforms list now (latest successful read at most LISTED_MAX_AGE old), not yet started."""
    lcon = cap.lines_db()
    try:
        listed = []
        for platform in ('prizepicks', 'underdog'):
            at, rows = cap.listed_now(lcon, platform, LISTED_MAX_AGE)
            st.setdefault('listed', {})[platform] = {'read_at': at, 'offers': len(rows)}
            listed += rows
    finally:
        lcon.close()
    now = time.time() if now_fn is None else now_fn()
    return [s for s in listed if _ts(s['start_utc']).timestamp() > now], now


def _fit(st, fs, version, fcon, read_maps_fn):
    """Admitted fit under the learning cycle's lock, with a 'running' marker before the forced export (a kill leaves it).
    -> (bundle or None, (maps, read_at, cached) or None)."""
    path = _fit_state_path()
    failures = int(fs.get('failures') or 0) if fs.get('state') == 'failed' else 0
    fadm = admission(FIT_RESERVE_MB)
    st['fit_admission'] = fadm
    if not fadm['allowed']:                     # memory pressure: a fixed retry, never counted as a failure
        _write_json(path, {'state': 'failed', 'failures': failures, 'failed_at': time.time(), 'reason': 'memory_admission'})
        return None, None
    hl = try_lock(heavy_lock_path())
    if hl is None:                              # a learning cycle is running: try again next pass (no failure)
        st['fit_deferred'] = 'heavy_child_running'
        return None, None
    loaded = None
    try:
        t = time.time()
        _write_json(path, {'state': 'running', 'started_at': t, 'failures': failures, 'pid': os.getpid(), 'version': version})
        fit_progress.begin(path.parent.parent, t, _write_json, rss_mb)
        try:
            loaded = load_maps_cached(force=True, read=read_maps_fn)
            maps = loaded[0]
            st['maps'] = {'count': len(maps), 'read_at': loaded[1], 'from_cache': loaded[2]}
            _guard(st, 'maps')
            timing = {}
            fresh = fit_bundle(maps, version, timing=timing)
            fit_at = now_iso()
            rss, peak = rss_mb()
            timing.update(wall_s=round(time.time() - t, 1), rss_mb=rss, peak_rss_mb=peak, maps=len(maps))
            fit_progress.stage("save_bundle")
            save_bundle(fresh, fit_at, fcon, timing)
            fresh['fit_at'] = fit_at
            st['fit'] = {**timing, 'artifact_id': fresh['artifact']['id'], 'examples': fresh['examples']}
            _write_json(path, {'state': 'ok', 'ok_at': time.time(), 'failures': 0, 'artifact_id': fresh['artifact']['id']})
            fit_progress.stage(result="ok")
            return fresh, loaded
        except Exception as e:                  # keep forecasting on the last bundle (MemoryError: the pass stops)
            st['fit_error'] = cap.safe_error(e)
            st['errors']['fit:' + type(e).__name__] += 1
            _write_json(path, {'state': 'failed', 'failures': failures + 1, 'failed_at': time.time(), 'reason': type(e).__name__})
            fit_progress.stage(result="memory_error" if isinstance(e, MemoryError) else "error")
            if isinstance(e, MemoryError):
                raise
            return None, loaded
    finally:
        fit_progress.detach()
        unlock(hl)


def only_delayed(con, s):
    """The app still lists this exact offer revision, with a saved, not withdrawn forecast, at a start after DLTV's by at most
    dota_identity.MOVED_START_S. DLTV's upcoming list drops a series at its old start, so nothing contradicts the match: the forecast
    (made before DLTV's start) stays. Anything else is withdrawn as before."""
    import dota_identity
    key = (s['platform'], str(s['offer_id']), s['revision'])
    row = con.execute('SELECT made_at, body FROM forecasts WHERE platform=? AND offer_id=? AND revision=? ORDER BY made_at DESC LIMIT 1',
                      key).fetchone()
    if not row:
        return False
    mark = con.execute('SELECT max(at) FROM withdrawals WHERE platform=? AND offer_id=? AND revision=?', key).fetchone()[0]
    if mark and _ts(mark) >= _ts(row[0]):
        return False
    listed = _ts(json.loads(row[1])['dltv']['series_start'])
    return _ts(row[0]) < listed and 0 < (_ts(s['start_utc']) - listed).total_seconds() <= dota_identity.MOVED_START_S


def _withdraw(st, fcon, s, reason):
    try:
        if withdraw(fcon, s, reason):
            st['withdrawn'] = st.get('withdrawn', 0) + 1
    except Exception as e:              # display marks only: counted, the pass goes on
        st['errors']['withdraw:' + type(e).__name__] += 1


def _opponent_record(doc, fixture):
    # Keep a narrow worker-only observation. Do not alter the frozen receipt.
    row = {k: doc.get(k) for k in ('id', 'identity', 'dltv', 'p_over', 'p_under', 'p_push',
           'offered_sides', 'side_chance', 'made_at', 'start_utc', 'projection', 'provenance')}
    row['lineup'] = [[p.get('player_id'), p.get('team_id')] for p in fixture['players']]
    row['verified_start'] = fixture.get('series_started_at')
    row['roles'] = {str(p.get('player_id')): p.get('role') for p in fixture['players']}
    return row


def _opponents(st, fcon, maps, docs, now_fn, last_hits=None):
    if now_fn is not None:
        return
    try:
        import dota_opponent_review
        seen = dota_opponent_review.observe(cap.journal_dir(), fcon, maps, docs, last_hits=last_hits)
        if seen:
            st['opponent_trials'] = seen
    except Exception as exc:
        st['opponent_trials'] = {'error': type(exc).__name__}


def _feedback(st, fcon, maps, docs, now_fn):
    try:
        import dota_feedback
        stamp = datetime.fromtimestamp(now_fn(), timezone.utc).isoformat() if now_fn else None
        st['feedback'] = dota_feedback.cycle(cap.journal_dir(), fcon, maps, docs, stamp)
        try:
            from forecast_feedback.quality import after_traces
            after_traces(cap.journal_dir(), "dota", now=stamp)
        except Exception:
            pass
    except Exception as exc:
        st['feedback'] = {'error': type(exc).__name__}
    _opponents(st, fcon, maps, docs, now_fn)
    if now_fn is None:
        try:
            from forecast_feedback import dota_duration
            from forecast_feedback import event_clock
            st["duration_clock"] = event_clock.record("game",cap.journal_dir(),"dota",maps)
            measured = dota_duration.observe(cap.journal_dir(), fcon, maps, docs)
            if measured:
                st["duration_trials"] = measured
        except Exception as exc:
            st["duration_trials"] = {"error": type(exc).__name__}
        try:
            from forecast_feedback import esports_single, event_clock, dota_duration
            if esports_single.enabled("dota"):
                extra = Path(cap.journal_dir()) / esports_single.STORE
                if event_clock.enabled(extra, "dota"):
                    st["single_clock"] = event_clock.record("game", extra, "dota", maps)
                measured = dota_duration.observe(cap.journal_dir(), fcon, maps, docs, single=True, budget=.6)
                if measured:
                    st["single_trials"] = measured
        except Exception as exc:
            st["single_trials"] = {"error": type(exc).__name__}
        if docs:
            try:
                from forecast_feedback import dota_exposure
                measured = dota_exposure.observe(cap.journal_dir(), maps, docs)
                if measured:
                    st["map_exposure"] = measured
            except Exception as exc:
                st["map_exposure"] = {"error": type(exc).__name__}
            try:
                from forecast_feedback import dota_matchup
                measured = dota_matchup.observe(cap.journal_dir(), maps, docs)
                if measured:
                    st["position_trials"] = measured
            except Exception as exc:
                st["position_trials"] = {"error": type(exc).__name__}


def _run_pass(st, read_maps_fn, read_fixtures_fn, now_fn, read_lh_fn=None):
    from dota_projection import History
    from dota_projection_candidate import project
    from dota_projection_job import timed_maps
    import dota_identity
    if read_maps_fn is None and now_fn is None:
        read_maps_fn = lambda: read_maps(status=st)
    adm = admission(PASS_RESERVE_MB)
    st['admission'] = adm
    if not adm['allowed']:
        st['refused'] = 'memory_admission'
        return
    version = model_version()
    st['model_version'] = version
    fcon = forecasts_db()
    try:
        bundle = load_bundle()
        due = (bundle is None or bundle.get('model_version') != version
               or time.time() - _ts(bundle['fit_at']).timestamp() >= FIT_EVERY)
        fs = fit_state()
        if due and fs.get('state') == 'failed':
            wait = FIT_RETRY_S if fs.get('reason') == 'memory_admission' else fit_backoff_s(fs.get('failures') or 1)
            # A changed fit implementation can retry a watchdog-killed old
            # version after the normal first cooldown. Admission, lock and
            # full exponential backoff for failures of this version still apply.
            if (bundle and bundle.get('model_version') != version
                    and fs.get('reason') == f'pass_exit_{WATCH_EXIT}' and fs.get('version') != version):
                wait = FIT_RETRY_S
            if time.time() - float(fs.get('failed_at') or 0) < wait:
                due = False                     # retried after the backoff, not every pass
                st['fit_backoff'] = {'failures': fs.get('failures'), 'reason': fs.get('reason'), 'wait_s': wait}
        listed, now = _listed(st, now_fn)
        if due and listed and now_fn is None and bundle is not None and bundle.get('model_version') == version:
            ok = (_read_json(cap.journal_dir() / 'pass_status.json') or {}).get('ok_at')
            if ok and time.time() - _ts(ok).timestamp() > FIT_FRESH:
                due = False                     # late pass: the listed offers first, the fit in the pass right after this one
                st['fit_after_next_pass'] = True
        trace.begin(st, listed)
        if not listed and not due:
            st['idle'] = True                   # nothing listed and no fit due: the maps are not even loaded
            return
        loaded = None
        if due:
            # The immutable previous bundle can be reloaded on failure.
            # Do not carry its full held-out rows through the next fit.
            bundle = None
            fresh, loaded = _fit(st, fs, version, fcon, read_maps_fn)
            bundle = fresh or load_bundle()
            _guard(st, 'fit')
        if bundle is None or bundle.get('model_version') != version:
            st['refused'] = 'no_bundle_for_this_model_version'
            return
        st['artifact_id'] = bundle['artifact']['id']
        if not listed:
            if loaded is not None:
                _feedback(st, fcon, loaded[0], [], now_fn)
            return
        if loaded is None:
            # the database export is forced only for an admitted fit; otherwise the cached copy (re-read after MAPS_EVERY)
            loaded = load_maps_cached(force=False, read=read_maps_fn)
            st['maps'] = {'count': len(loaded[0]), 'read_at': loaded[1], 'from_cache': loaded[2]}
            _guard(st, 'maps')
        maps, maps_read_at, _ = loaded
        if read_fixtures_fn is None:
            con = cap.ro_connect()
            try:
                fixtures = dota_identity.load_fixtures(con)
            finally:
                con.close()
        else:
            fixtures = read_fixtures_fn()
        fixtures_read_at = now_iso()
        acon = dota_identity.aliases_db()
        try:
            resolved = dota_identity.resolve(listed, fixtures, acon)
        finally:
            acon.close()
        st['identity'] = dota_identity.summary(resolved)
        selected, _ = timed_maps(maps)
        maps_by_id = {g['map_id']: g for g in selected}
        history = History(selected)
        _guard(st, 'history')
        slim = cap.db_bytes('forecasts.db') > FORECAST_SOFT_BUDGET
        st['slim_bodies'] = slim
        trials = []
        for s in listed:
            if s.get('variant', 'standard') != 'standard':
                st['excluded']['adjusted_line_not_forecast'] += 1
                trace.mark(st, s, 'not_supported', 'adjusted_line')
                continue
            if not stat_supported(s['stat']):
                st['excluded']['unsupported_stat'] += 1
                trace.mark(st, s, 'not_supported', 'unsupported_stat')
                continue
            r = resolved.get(s['state_id']) or {'status': 'unmatched', 'reason': 'not_resolved'}
            if r['status'] != 'matched':
                st['excluded'][f"identity_{r['status']}"] += 1
                trace.mark(st, s, 'identity_mismatch', r.get('reason'))
                if r.get('reason') == 'event_alias_series_not_listed' and only_delayed(fcon, s):
                    st['kept_delayed'] = st.get('kept_delayed', 0) + 1
                else:
                    _withdraw(st, fcon, s, f"identity_{r['status']}")
                continue
            fixture = r['fixture']
            made = datetime.now(timezone.utc) if now_fn is None else datetime.fromtimestamp(now_fn(), timezone.utc)
            made_at = made.isoformat()
            if not _pregame(s, fixture, made):
                st['excluded']['started'] += 1
                trace.mark(st, s, 'started', 'clock_closed')
                continue
            try:
                forecast = project(to_record(s, r), _model_fixture(s, r), history, bundle, made_at)
                prov = provenance(forecast, s, r, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at)
                if not prov['all_inputs_before_made_at']:
                    st['excluded']['input_after_made_at'] += 1
                    trace.mark(st, s, 'model_refusal', 'future_input')
                    _withdraw(st, fcon, s, 'input_after_made_at')
                    continue
                doc = compact(forecast, s, r, fixture, prov, bundle, slim)
                if now_fn is None and not _pregame(s, fixture, datetime.now(timezone.utc)):
                    st['excluded']['started'] += 1
                    trace.mark(st, s, 'started', 'clock_closed')
                    continue
                out = write_forecast(fcon, doc, now)
                trace.mark(st, s, 'ready', out)
                if out == 'written':
                    st['written'] += 1
                    trial = _opponent_record(doc, fixture)
                    # Keep extra side attestations off the forecast, card and native identity.
                    if s.get('platform') == 'underdog' and len(trial.get('offered_sides') or []) == 1:
                        trial["one_way_source"] = {k:s.get(k) for k in (
                            "platform","variant","offer_id","state_id","revision","line","sides",
                            "event_id","player_id","stat","scope","graded_by","promotional")}
                    trials.append(trial)
                    try:
                        write_card_facts(fcon, doc, forecast, bundle)
                    except Exception as e:      # display facts only: counted, the forecast stands
                        st['errors']['card_facts:' + type(e).__name__] += 1
                else:
                    st['skipped'][out] += 1
            except ValueError as e:
                st['excluded']['engine:' + str(e)[:60]] += 1
                trace.mark(st, s, 'model_refusal', 'engine')
                _withdraw(st, fcon, s, 'engine')
            except Exception as e:          # one offer's failure never stops the others (counted by type)
                st['errors']['offer:' + type(e).__name__] += 1
                trace.mark(st, s, 'worker_error', 'offer_processing')
                st['last_offer_error'] = cap.safe_error(e)
                _withdraw(st, fcon, s, 'error')
        _feedback(st, fcon, maps, trials, now_fn)
        if _c2_enabled():
            # cohort c2 (dota_cohort2, SCOUT_DOTA_FORECAST_C2, default off): the same offers, identities and History, its own
            # bundle and journal. Off: not imported, nothing read or written. Runs before the fantasy cohort: forecast_listed
            # never raises, so c2 never stops fantasy, and a fantasy MemoryError (its _guard) can never starve c2.
            import dota_cohort2
            dota_cohort2.forecast_listed(st, listed, resolved, history, maps_by_id, maps_read_at, fixtures_read_at, now_fn, now)
        if fantasy_on():
            # SCOUT_DOTA_FANTASY_FORECAST=1 only: a separate cohort in its own journal (fantasy.db). Off: dota_fantasy is never
            # imported, no last hit is read and fantasy.db is never opened. Its errors stay under st['fantasy'] only.
            try:
                _fantasy_pass(st, listed, resolved, history, selected, maps_by_id, maps_read_at, fixtures_read_at, bundle,
                              version, read_lh_fn, now, now_fn)
            except MemoryError:
                raise
            except Exception as e:      # the fantasy cohort never stops the existing one
                fs = _fantasy_st(st)
                fs['failed'] = cap.safe_error(e)
                fs['errors']['fantasy:' + type(e).__name__] += 1
    finally:
        fcon.close()


# ------------------------------------------------------------------------------------------------------------ fantasy cohort

FANTASY_FLAG = 'SCOUT_DOTA_FANTASY_FORECAST'      # = dota_fantasy.FLAG; kept here so the worker parent never imports the model


def fantasy_on():
    """SCOUT_DOTA_FANTASY_FORECAST=1 (default off), checked before any import of dota_fantasy (which loads numpy): the
    long-lived worker parent stays exactly as on main."""
    return os.environ.get(FANTASY_FLAG) == '1'


def _fantasy_st(st):
    fs = st.setdefault('fantasy', {})
    for k in ('excluded', 'skipped', 'errors'):
        fs.setdefault(k, Counter())
    fs.setdefault('written', 0)
    fs.setdefault('withdrawn', 0)
    return fs


def _fantasy_withdraw(fs, fcon, s, reason):
    """_withdraw for the fantasy journal, counted under st['fantasy'] only (never the existing cohort's counters)."""
    try:
        if withdraw(fcon, s, reason):
            fs['withdrawn'] += 1
    except Exception as e:
        fs['errors']['withdraw:' + type(e).__name__] += 1


def fantasy_db():
    """The fantasy cohort's own append-only journal (same schema as forecasts.db; never read by the member display or by
    DOTA-REL-1)."""
    return cap.connect('fantasy.db', FORECAST_SCHEMA)


def read_lh():
    """Last hits of the engine's 6-month window ((map_id, player_id, last_hits) rows) over a forced read-only session."""
    con = cap.ro_connect()
    try:
        with con.cursor() as cur:
            cur.execute('''SELECT p.map_id,p.player_id,p.last_hits FROM dota.game_players p JOIN dota.games g USING(map_id)
                JOIN dota.series s ON s.series_id=g.series_id
                WHERE s.status='finished' AND s.ended_at < now() AND s.ended_at >= now()-interval '6 months'
                AND p.player_id IS NOT NULL ORDER BY p.map_id,p.slot LIMIT %s''', (MAP_ROWS_LIMIT + 1,))
            rows = cur.fetchall()
    finally:
        con.close()
    if len(rows) > MAP_ROWS_LIMIT:
        raise ValueError('last-hit export exceeds row budget')
    return [list(r) for r in rows]


def load_lh_cached(read=None, force=False):
    """(lh_index, read_at): the last hits, re-read with the maps cadence (MAPS_EVERY), cached in cache/lh.json.gz."""
    import dota_fantasy
    path = cache_dir() / 'lh.json.gz'
    cached = None
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            cached = json.load(f)
    except (OSError, ValueError, EOFError):
        cached = None
    age = time.time() - _ts(cached['read_at']).timestamp() if cached else None
    if cached and not force and age < MAPS_EVERY:
        return dota_fantasy.lh_index_from_rows(cached['rows']), cached['read_at']
    try:
        rows = (read or read_lh)()
    except Exception:
        if cached and age < MAPS_MAX_AGE:
            return dota_fantasy.lh_index_from_rows(cached['rows']), cached['read_at']
        raise
    read_at = now_iso()
    tmp = path.with_name(path.name + f'.{os.getpid()}.part')
    with gzip.open(tmp, 'wt', encoding='utf-8') as f:
        json.dump({'read_at': read_at, 'rows': rows}, f)
    os.replace(tmp, path)
    return dota_fantasy.lh_index_from_rows(rows), read_at


def load_fantasy_bundle(model_version, artifact_id):
    b = _read_json(cache_dir() / 'fantasy_bundle.json')
    if not b or b.get('model_version') != model_version or b.get('kad_artifact_id') != artifact_id:
        return None
    return b


def compact_fantasy(fc, state, resolution, fixture, prov, bundle, fbundle, fversion):
    """The frozen fantasy forecast body (dota_prematch_fantasy_forecast_v1): identity with the fantasy model version and the
    formula version, offered sides only, push and void apart, the four marginal means and the dependence rule. Never a letter,
    a stake or a pick."""
    from dota_projection import digest
    import dota_fantasy
    sides = [s for s in ('over', 'under') if state['sides'][s]['offered']]
    decided = fc['p_over'] + fc['p_under']
    identity = {'platform': state['platform'], 'offer_id': state['offer_id'], 'offer_key': state['offer_key'],
                'revision': state['revision'], 'player_id': state['player_id'], 'platform_player_key': resolution['platform_player_key'],
                'event_id': state['event_id'], 'stat': state['stat'], 'scope': state['scope'], 'line': state['line'],
                'model_version': fversion, 'artifact_id': bundle['artifact']['id'], 'fantasy_artifact_id': fbundle['id'],
                'formula_version': dota_fantasy.FORMULA.formula_version}
    keys = set(bundle['artifact']['keys'])
    inputs = {'values': {k: v for k, v in fc['facts']['values'].items() if k in keys},
              'lh_features': fc['components']['lh_features'], 'per_map_means': fc['components']['per_map_means'],
              'lineup': sorted([str(p['player_id']), str(p['team_id']), p.get('role')] for p in fixture['players']),
              'lh_nb_size': fc['components']['lh_nb_size'],
              'input_map_ids': fc['facts'].get('input_map_ids') or [], 'void_basis': fc.get('void_basis')}
    # The last-hit read time is provenance (prov['last_hits']['source_read_at']), never an input: a cache refresh with the same
    # values must not change inputs_digest (it would append a content-identical row every GAP_S).
    doc = {'kind': 'dota_prematch_fantasy_forecast_v1', 'identity': identity, 'identity_key': digest(identity),
           'made_at': fc['made_at'], 'start_utc': state['start_utc'],
           'dltv': {'series_id': fixture['series_id'], 'series_start': fixture['started_at'], 'player_id': resolution['dltv_player_id'],
                    'team_id': resolution['dltv_team_id'], 'tier': resolution.get('tier'), 'team_basis': resolution.get('team_basis'),
                    'match': resolution.get('reason'), 'stand_in': resolution.get('stand_in')},
           'offered_sides': sides, 'formula': dota_fantasy.FORMULA.provenance(),
           'p_over': fc['p_over'], 'p_under': fc['p_under'], 'p_push': fc['p_push'],
           'probabilities': 'conditional_on_all_scoped_maps_played', 'p_void': fc.get('p_void'),
           'side_chance': {s: (fc['p_' + s] / decided if decided > 0 else None) for s in sides},
           'projection': fc['projection'], 'median': fc['median'], 'range80': fc['range80'],
           'base_projection': fc['base_projection'], 'residual_series': fc['residual_series'],
           'residual_pool': fc['residual_pool'], 'residual_kind': fc['residual_kind'], 'dependence': dota_fantasy.SETTINGS,
           # DOTA-FAN-1 comparators, frozen at made_at (outside inputs: derived from them, never a forecast, never shown)
           'independence_baseline': fc['independence_baseline'], 'history_baseline': fc['history_baseline'],
           'inputs': inputs, 'inputs_digest': digest(inputs), 'provenance': prov, 'identity_version': identity_version(),
           'release_allowed': False}
    doc['id'] = digest(doc)
    return doc


def _fantasy_pass(st, listed, resolved, history, selected, maps_by_id, maps_read_at, fixtures_read_at, bundle, version,
                  read_lh_fn, now, now_fn):
    """The fantasy cohort (SCOUT_DOTA_FANTASY_FORECAST=1): Underdog 'Fantasy Points in Games 1+2' standard lines, the joint
    K/A/D/LH model (dota_fantasy), frozen forecasts appended to fantasy.db. The existing cohort's rows are never touched."""
    import dota_fantasy
    fs = _fantasy_st(st)
    fversion = dota_fantasy.model_version(version)
    fs['model_version'] = fversion
    todo = []
    for s in listed:
        if 'fantasy' not in str(s.get('stat') or '').casefold():
            continue
        why = dota_fantasy.supported(s)
        if why:
            fs['excluded'][why] += 1
            continue
        todo.append(s)
    fs['offers'] = len(todo)
    if not todo:
        return
    lh_index, lh_read_at = load_lh_cached(read_lh_fn)
    fs['lh'] = {'rows': len(lh_index), 'read_at': lh_read_at}
    _guard(st, 'fantasy_lh')
    fbundle = load_fantasy_bundle(fversion, bundle['artifact']['id'])
    fcon = fantasy_db()
    try:
        if fbundle is None:
            t = time.time()
            fbundle = dota_fantasy.fit(history, selected, lh_index, bundle)
            fbundle.update(model_version=fversion, fit_at=now_iso())
            rss, peak = rss_mb()
            timing = {'wall_s': round(time.time() - t, 1), 'rss_mb': rss, 'peak_rss_mb': peak,
                      'residual_rows': len(fbundle['residual_rows']), 'lh_rows': fbundle['lh_model']['rows']}
            _write_json(cache_dir() / 'fantasy_bundle.json', fbundle)
            body = {k: v for k, v in fbundle.items() if k != 'residual_rows'}
            body.update(fit=timing, residual_rows_digest=cap.digest(fbundle['residual_rows']))
            with fcon:
                fcon.execute('INSERT OR IGNORE INTO models VALUES(?,?,?,?)',
                             (fbundle['id'], fversion, fbundle['fit_at'], json.dumps(body, sort_keys=True, default=str)))
            fs['fit'] = {**timing, 'fantasy_artifact_id': fbundle['id']}
            _guard(st, 'fantasy_fit')
        fs['fantasy_artifact_id'] = fbundle['id']
        trials = []
        for s in todo:
            r = resolved.get(s['state_id']) or {'status': 'unmatched', 'reason': 'not_resolved'}
            if r['status'] != 'matched':
                fs['excluded'][f"identity_{r['status']}"] += 1
                _fantasy_withdraw(fs, fcon, s, f"identity_{r['status']}")
                continue
            fixture = r['fixture']
            made = datetime.now(timezone.utc) if now_fn is None else datetime.fromtimestamp(now_fn(), timezone.utc)
            made_at = made.isoformat()
            if not _pregame(s, fixture, made):
                fs['excluded']['started'] += 1
                continue
            try:
                fc = dota_fantasy.project(to_record(s, r), _model_fixture(s, r), history, bundle, fbundle, made_at, lh_index)
                prov = provenance(fc, s, r, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at)
                prov['last_hits'] = {'source_read_at': lh_read_at, 'rule': 'game_players.last_hits of the same map rows as '
                                     'the engine window (History.before); read before made_at'}
                if not prov['all_inputs_before_made_at'] or _ts(lh_read_at) > _ts(made_at):
                    fs['excluded']['input_after_made_at'] += 1
                    _fantasy_withdraw(fs, fcon, s, 'input_after_made_at')
                    continue
                doc = compact_fantasy(fc, s, r, fixture, prov, bundle, fbundle, fversion)
                if now_fn is None and not _pregame(s, fixture, datetime.now(timezone.utc)):
                    fs['excluded']['started'] += 1
                    continue
                out = write_forecast(fcon, doc, now)
                if out == 'written':
                    fs['written'] += 1
                    trials.append(_opponent_record(doc, fixture))
                else:
                    fs['skipped'][out] += 1
            except ValueError as e:
                fs['excluded']['engine:' + str(e)[:60]] += 1
                _fantasy_withdraw(fs, fcon, s, 'engine')
            except Exception as e:
                fs['errors']['fantasy_offer:' + type(e).__name__] += 1
                fs['last_offer_error'] = cap.safe_error(e)
                _fantasy_withdraw(fs, fcon, s, 'error')
        _opponents(fs, fcon, selected, trials, now_fn, last_hits=lh_index)
        _guard(st, 'fantasy_forecasts')
    finally:
        fcon.close()


def _c2_enabled():
    return os.environ.get('SCOUT_DOTA_FORECAST_C2') == '1' and enabled()


# ------------------------------------------------------------------------------------------------------------ worker loop

_TURN = {'turn': None}          # the helper-job turn the running child holds (membudget): released when the child is gone


def _take_turn(name, reserve, **kw):
    import membudget
    _end_turn()
    _TURN['turn'] = membudget.take_turn(name, reserve, **kw)
    return _TURN['turn']


def _end_turn(outcome=None):
    turn, _TURN['turn'] = _TURN['turn'], None
    if turn is not None:
        turn.outcome = outcome or turn.outcome
        turn.release()


def _turn_popen():
    return _TURN['turn'].popen() if _TURN['turn'] is not None else {}


def _turn_child(child):
    if _TURN['turn'] is not None and getattr(child, 'pid', None):
        _TURN['turn'].child(child.pid)


def _spawn_pass():
    cmd = [sys.executable, '-m', 'dota_forecast_worker', 'pass']
    if os.name == 'posix' and shutil.which('nice'):
        cmd = ['nice', '-n', '5'] + cmd                 # on top of the worker's nice 15: effective 19 (the lowest)
    log = cap.journal_dir() / 'pass.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > 2_000_000:
        log.replace(log.with_suffix('.log.1'))
    fh = open(log, 'ab')
    try:
        return subprocess.Popen(cmd, cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=fh, env=_child_env(), **_turn_popen(),
                                creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0) if os.name == 'nt' else 0)
    finally:
        fh.close()


def status_doc(capture, worker):
    lcon = cap.lines_db()
    try:
        lines = cap.counts(lcon)
    finally:
        lcon.close()
    fcon = forecasts_db()
    try:
        f = {'total': fcon.execute('SELECT count(*) FROM forecasts').fetchone()[0],
             'by_platform': dict(fcon.execute('SELECT platform,count(*) FROM forecasts GROUP BY platform').fetchall()),
             'last_made_at': fcon.execute('SELECT max(made_at) FROM forecasts').fetchone()[0],
             'models': fcon.execute('SELECT count(*) FROM models').fetchone()[0]}
    finally:
        fcon.close()
    import dota_identity
    acon = dota_identity.aliases_db()
    try:
        aliases = dict(acon.execute('SELECT event,count(*) FROM alias_events GROUP BY event').fetchall())
    finally:
        acon.close()
    return {'updated_at': now_iso(), 'release_allowed': False, 'lines': lines,
            'capture': {'written_this_run': dict(capture.written), 'errors': dict(capture.errors), 'last_error': capture.last_error,
                        'pp_board_seen': capture.pp_seen},
            'forecasts': f, 'alias_events': aliases, 'last_pass': _read_json(cap.journal_dir() / 'pass_status.json'),
            'fit_state': fit_state() or None, 'pass_watch': _read_json(cap.journal_dir() / 'pass_watch.json'),
            'worker': worker,
            'bytes': {n: cap.db_bytes(n) for n in ('lines.db', 'forecasts.db', 'aliases.db')},
            'budget': {n: {'bytes': cap.db_bytes(n), 'soft_budget': b, 'over': cap.db_bytes(n) > b}
                       for n, b in (('lines.db', cap.LINES_SOFT_BUDGET), ('forecasts.db', FORECAST_SOFT_BUDGET))},
            **({'c2': _c2_status()} if _c2_enabled() else {}),
            **_fantasy_status()}


def _fantasy_status():
    """Owner status of the fantasy cohort; nothing (the status file unchanged) while SCOUT_DOTA_FANTASY_FORECAST is off. Never
    imports dota_fantasy (numpy) in either state: the worker parent calls this every loop."""
    if not fantasy_on():
        return {}
    try:
        con = fantasy_db()
        try:
            return {'fantasy': {'flag': FANTASY_FLAG, 'total': con.execute('SELECT count(*) FROM forecasts').fetchone()[0],
                                'by_model_version': dict(con.execute('SELECT model_version,count(*) FROM forecasts GROUP BY 1').fetchall()),
                                'last_made_at': con.execute('SELECT max(made_at) FROM forecasts').fetchone()[0],
                                'models': con.execute('SELECT count(*) FROM models').fetchone()[0],
                                'withdrawals': con.execute('SELECT count(*) FROM withdrawals').fetchone()[0],
                                'bytes': cap.db_bytes('fantasy.db'), 'release_allowed': False}}
        finally:
            con.close()
    except Exception as e:
        # like _c2_status: a fantasy journal fault stays inside the fantasy block and never stops status.json being written
        return {'fantasy': {'flag': FANTASY_FLAG, 'error': cap.safe_error(e), 'release_allowed': False}}


def _c2_status():
    try:
        import dota_cohort2
        return dota_cohort2.status()
    except Exception as e:
        return {'error': cap.safe_error(e)}


def _pass_retry(attempts):
    """Retry handled failures at most once per capture tick, then back off to normal."""
    return min(PASS_EVERY, CAPTURE_EVERY * (2 ** min(max(attempts - 1, 0), 3)))


def main(sleep=time.sleep, loops=None, clock=time.time, spawn=None, getppid=os.getppid, check_parent=None, spawn_c2=None):
    """The worker process. Capture every CAPTURE_EVERY, one pass child at a time every PASS_EVERY. One worker per disk
    (worker.lock, taken only once the flag is on); exits when server.py is gone (POSIX parent change) and always stops its
    running pass child on the way out. -> the worker status (tests)."""
    spawn = spawn or _spawn_pass
    check_parent = os.name == 'posix' if check_parent is None else check_parent
    parent = getppid()
    capture = Capture()
    worker = {'started_at': now_iso(), 'passes': 0, 'pass_timeouts': 0, 'pass_refused': 0, 'pid': os.getpid()}
    child, child_at, next_pass, failures = None, 0.0, 0.0, 0
    pass_pending = False            # a pass refused for memory keeps its place ahead of the c2 fit (cohort-1 passes come first)
    child_kind = 'pass'             # 'c2fit' only with SCOUT_DOTA_FORECAST_C2=1 (one child at a time, either kind)
    lock = None
    n = 0
    try:
        while loops is None or n < loops:
            n += 1
            if not enabled():
                sleep(CAPTURE_EVERY)
                continue
            if lock is None:
                lock = try_lock(cap.journal_dir() / 'worker.lock')
                if lock is None:
                    return {'exit': 'another_worker_running'}
            if check_parent and getppid() != parent:
                worker['exit'] = 'parent_gone'
                break
            empty = False
            try:
                empty = capture.once() is True
            except Exception as e:
                capture.errors['capture'] += 1
                capture.last_error = cap.safe_error(e)
            now = clock()
            if child is not None and child.poll() is not None:
                if child_kind == 'c2fit':
                    worker['last_c2_fit_exit'] = child.returncode
                    if child.returncode != 0:
                        _c2_mark(f'exit_{child.returncode}')
                else:
                    worker['last_pass_exit'] = child.returncode
                    if child.returncode == PASS_FAILED:
                        failures += 1
                        next_pass = child_at + _pass_retry(failures)
                        worker['pass_failures'] = worker.get('pass_failures', 0) + 1
                        pass_pending = True
                    else:
                        failures = 0   # crashes and memory stops retain the ordinary admission cadence
                    if child.returncode != 0 and _mark_fit_interrupted(f'pass_exit_{child.returncode}'):
                        worker['fit_interrupted'] = worker.get('fit_interrupted', 0) + 1
                _end_turn(f'exit {child.returncode}' if child.returncode else None)
                child, child_kind = None, 'pass'
            if child is not None and now - child_at > (_c2_fit_timeout() if child_kind == 'c2fit' else PASS_TIMEOUT):
                child.kill()
                try:
                    child.wait(timeout=10)
                except Exception:
                    pass
                if child_kind == 'c2fit':
                    worker['c2_fit_timeouts'] = worker.get('c2_fit_timeouts', 0) + 1
                    _c2_mark('timeout_kill')
                else:
                    worker['pass_timeouts'] += 1
                    if _mark_fit_interrupted('pass_timeout_kill'):
                        worker['fit_interrupted'] = worker.get('fit_interrupted', 0) + 1
                _end_turn('stopped: too long')
                child, child_kind = None, 'pass'
            if child is None and now >= next_pass:
                try:
                    adm = admission(PASS_RESERVE_MB)
                    # A confirmed empty pass still runs cleanup and any due fit.
                    # Only its right to interrupt learning changes, one tick at a time.
                    turn = _take_turn('dota-pass', PASS_RESERVE_MB, max_wait_s=PASS_WAIT, urgent=not empty)
                    if adm['allowed'] and turn is not None:
                        child, child_at, next_pass = spawn(), now, now + PASS_EVERY
                        worker['passes'] += 1
                        pass_pending = False
                        _turn_child(child)
                        if child is None:
                            _end_turn('not started')
                    else:                               # no room, or another helper job's turn: asked again on the next worker turn
                        _end_turn('no room')
                        worker['pass_refused' if not adm['allowed'] else 'pass_waited'] = \
                            worker.get('pass_refused' if not adm['allowed'] else 'pass_waited', 0) + 1
                        pass_pending = True
                    worker['admission'] = adm
                except Exception as e:
                    _end_turn('not started')
                    worker['spawn_error'] = cap.safe_error(e)
                    failures += 1
                    pass_pending = True
                    next_pass = now + _pass_retry(failures)
            if child is None and not pass_pending and _c2_enabled():
                try:
                    started = _c2_maybe_spawn(worker, spawn_c2)
                    if started is not None:
                        child, child_at, child_kind = started, now, 'c2fit'
                        _turn_child(child)
                except Exception as e:
                    _end_turn('not started')
                    worker['c2_spawn_error'] = cap.safe_error(e)
            try:
                _write_json(cap.journal_dir() / 'status.json', status_doc(capture, worker))
            except Exception as e:
                capture.last_error = cap.safe_error(e)
            sleep(CAPTURE_EVERY)
    finally:
        if child is not None and child.poll() is None:
            try:
                child.kill()
            except Exception:
                pass
            if child_kind == 'c2fit':
                # the c2 fit child stopped with the worker: its 'running' state becomes a counted failure now (a worker
                # killed before this line is covered by dota_cohort2.fit_due's stale-state rule)
                try:
                    child.wait(timeout=10)
                except Exception:
                    pass
                _c2_mark('worker_exit')
        _end_turn('worker ended')
        unlock(lock)
    return worker


def _c2_fit_timeout():
    import dota_cohort2
    return dota_cohort2.FIT_TIMEOUT


def _c2_mark(reason):
    try:
        import dota_cohort2
        if reason == f'exit_{PRESSURE_EXIT}':
            fs = dota_cohort2.fit_state()
            if fs.get('state') == 'running':
                _write_json(dota_cohort2._state_path(), {'state': 'failed', 'failures': int(fs.get('failures') or 0),
                                                         'failed_at': time.time(), 'reason': 'memory_admission'})
                dota_cohort2.count('refused')
            return
        dota_cohort2.mark_interrupted(reason)
    except Exception:
        pass


def _c2_maybe_spawn(worker, spawn_c2=None):
    """A c2 fit child when the c2 fit is due, no listed offer starts within dota_cohort2.NEAR_START_S (cohort-1 passes come
    first) and memory admits it. -> the child or None. main() never calls this while a pass refused for memory is waiting for
    its retry: that pass takes the child slot first."""
    import dota_cohort2
    due, why = dota_cohort2.fit_due()
    if not due:
        return None
    if not dota_cohort2.quiet_window():
        worker['c2_fit_deferred_near_start'] = worker.get('c2_fit_deferred_near_start', 0) + 1
        return None
    adm = admission(dota_cohort2.FIT_RESERVE_MB)
    worker['c2_admission'] = adm
    if not adm['allowed']:
        worker['c2_fit_refused'] = worker.get('c2_fit_refused', 0) + 1
        return None
    if _take_turn('dota-c2-fit', dota_cohort2.FIT_RESERVE_MB, max_wait_s=3600) is None:
        worker['c2_fit_waited'] = worker.get('c2_fit_waited', 0) + 1
        return None
    worker['c2_fit_spawns'] = worker.get('c2_fit_spawns', 0) + 1     # spawns, not fits: outcomes are in c2_fit_daily.json
    dota_cohort2.count('spawned')
    return (spawn_c2 or dota_cohort2.spawn_fit)()


SUP = {'proc': None, 'starts': 0, 'started_at': None, 'last_exit': None}


def supervise(sleep=time.sleep, popen=subprocess.Popen):
    """server.py thread (started only when SCOUT_DOTA_FORECAST_JOB=1): keep one worker process running at low priority, with
    backoff (1 min doubling to 30 min, reset after an hour up) - the lol_center_supervise pattern."""
    if not enabled():
        return
    sleep(int(os.environ.get('DOTA_FORECAST_START_DELAY', '120')))
    backoff = 60
    while enabled():
        cmd = [sys.executable, '-m', 'dota_forecast_worker']
        if os.name == 'posix' and shutil.which('nice'):
            cmd = ['nice', '-n', '15'] + cmd
        t0 = time.time()
        try:
            d = cap.journal_dir()
            d.mkdir(parents=True, exist_ok=True)
            log = d / 'worker.log'
            if log.exists() and log.stat().st_size > 5_000_000:
                log.replace(log.with_suffix('.log.1'))
            with open(log, 'ab') as fh:
                SUP['proc'] = popen(cmd, cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=fh, env=_child_env(),
                                    creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0) if os.name == 'nt' else 0)
                SUP['starts'] += 1
                SUP['started_at'] = now_iso()
                SUP['proc'].wait()
            SUP['last_exit'] = {'at': now_iso(), 'code': SUP['proc'].returncode}
        except Exception as e:
            SUP['last_exit'] = {'at': now_iso(), 'error': cap.safe_error(e)}
        backoff = 60 if time.time() - t0 > 3600 else min(1800, backoff * 2)
        sleep(backoff)


def admin_status():
    """Owner tools only (/admin/dota/capture.json): the worker's status file and the supervisor's process state. Counts and
    timings only; no secrets, no bodies, no member-facing verdict."""
    p = SUP.get('proc')
    on = enabled()
    status = _read_json(cap.journal_dir() / 'status.json') or {'note': 'not written yet'}
    attempts = fit_progress.history(cap.journal_dir()) if on else []
    if attempts and isinstance(status, dict):
        status['fit_attempts'] = attempts
    return {'enabled': on, 'flag': cap.FLAG,
            'supervisor': {'running': bool(p and p.poll() is None), 'starts': SUP['starts'], 'started_at': SUP['started_at'],
                           'last_exit': SUP['last_exit']},
            'status': status}


def entry(argv, oom_path='/proc/self/oom_score_adj'):
    """Process entry (`python -m dota_forecast_worker [pass]`): first in line for the OOM killer, then the worker loop, or
    (pass) the resident-size watcher + one pass. The only place process-wide settings are made (never inside pytest)."""
    prefer_oom_kill(oom_path)
    if argv == ['pass']:
        _CHILD['on'] = True
        start_watch()
        return run_pass()
    return main()


if __name__ == '__main__':
    if sys.argv[1:] == ['pass']:
        result = entry(['pass'])
        print(json.dumps(result, indent=1, default=str))
        if result.get('failed'):
            sys.exit(PASS_FAILED)
    else:
        try:
            entry([])
        except Exception:
            traceback.print_exc()
            raise
