"""Memory-bounded caches for the web process (2026-10-18: Render killed the service three times for using over 2 GB -
the in-memory BO3.gg caches were bounded by entry COUNT, and one cached BO3.gg response can take ~170 KB as Python
objects, so 20,000-40,000 entries could exceed the whole container). Everything held here also lives on disk (the
packed cache) or is recomputed on a miss, so evicting an entry only costs a re-read - never data."""
import json
import os
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

# measured 2026-10-18 on the production cache: Python objects take ~3.2-4.4x the JSON text (27.9 KB vs 6.4 KB for a map
# scoreboard, 172.6 KB vs 54.2 KB for a BO3.gg list)
PY_OVER_JSON = 4.0


def json_cost(data):
    """Approximate bytes `data` occupies as Python objects (from its JSON length)."""
    try:
        return int(len(json.dumps(data, separators=(",", ":"), default=str)) * PY_OVER_JSON) + 200
    except (TypeError, ValueError):
        return 50_000


class BudgetLRU:
    """A dict-like LRU cache bounded by total approximate bytes (and by entry count). Thread-safe."""

    def __init__(self, name, max_mb, max_items=None, cost=json_cost):
        self.name, self.max_bytes, self.max_items, self.cost = name, int(max_mb * 1e6), max_items, cost
        self._d = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.evictions = 0

    def get(self, key, default=None):
        with self._lock:
            hit = self._d.get(key)
            if hit is None:
                return default
            self._d.move_to_end(key)
            return hit[0]

    def __contains__(self, key):
        with self._lock:
            return key in self._d

    def __getitem__(self, key):
        v = self.get(key, _MISSING)
        if v is _MISSING:
            raise KeyError(key)
        return v

    def __setitem__(self, key, value):
        self.put(key, value)

    def put(self, key, value, cost=None):
        c = self.cost(value) if cost is None else cost
        if c > self.max_bytes:
            return                                   # bigger than the whole budget: not cached (read from disk each time)
        with self._lock:
            old = self._d.pop(key, None)
            if old is not None:
                self._bytes -= old[1]
            self._d[key] = (value, c)
            self._bytes += c
            while self._d and (self._bytes > self.max_bytes or (self.max_items and len(self._d) > self.max_items)):
                _, (_, oc) = self._d.popitem(last=False)
                self._bytes -= oc
                self.evictions += 1

    def pop(self, key, default=None):
        with self._lock:
            old = self._d.pop(key, None)
            if old is None:
                return default
            self._bytes -= old[1]
            return old[0]

    def clear(self):
        with self._lock:
            self._d.clear()
            self._bytes = 0

    def cap_mb(self, maximum):
        """Lower a cache budget without changing the cached values or its disk backing."""
        with self._lock:
            self.max_bytes = min(self.max_bytes, max(0, int(maximum * 1e6)))
            while self._d and self._bytes > self.max_bytes:
                _, (_, cost) = self._d.popitem(last=False)
                self._bytes -= cost
                self.evictions += 1

    def __len__(self):
        return len(self._d)

    def items(self):
        with self._lock:
            return [(k, v[0]) for k, v in self._d.items()]

    def keys(self):
        with self._lock:
            return list(self._d.keys())

    def stats(self):
        return {"entries": len(self._d), "mb": round(self._bytes / 1e6, 1), "budget_mb": round(self.max_bytes / 1e6),
                "evictions": self.evictions}


_MISSING = object()


def env_mb(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


ADMIT_SHARE, STOP_SHARE = 0.88, 0.90      # of the container's limit: a job may start below / a repeatable job is stopped above


def held_mb(memory):
    """Memory the kernel cannot take back (there is no swap): process memory plus shared memory. None = not measured."""
    anon = memory.get("container_anon_mb")
    return None if anon is None else anon + max(0, (memory.get("container_detail_mb") or {}).get("shmem") or 0)


def by_held():
    """False with SCOUT_ANON_ADMISSION=0: the calculation before 2026-12-23 (clean inactive file pages count as free)."""
    return os.environ.get("SCOUT_ANON_ADMISSION", "1") != "0"


def worker_headroom(memory, reserve_mb=578):
    """May a helper job start whose peak is `reserve_mb`? Memory nothing can take back plus that peak stays under 88% of
    the limit, so the file cache keeps at least 10% (2026-12-23: file cache counted as free let jobs start at 3.6 GB of
    process memory; without its cache every process read the disk again and the site stood still, then ran out of memory).

    Without the process-memory figure the older calculation holds: only clean inactive file pages count as free. Missing
    cgroup measurements leave local/non-container execution unchanged.
    """
    limit, current = memory.get("container_limit_mb"), memory.get("container_mb")
    if not limit or current is None:
        return {"allowed": True, "reason": "container measurement unavailable"}
    held = held_mb(memory) if by_held() else None
    if held is not None:
        headroom = max(0, limit * ADMIT_SHARE - held)
    else:
        detail = memory.get("container_detail_mb") or {}
        reclaimable = max(0, detail.get("inactive_file", 0) - detail.get("dirty", 0)
                          - detail.get("writeback", 0) - detail.get("shmem", 0))
        headroom = max(0, limit - max(0, current - reclaimable))
    return {"allowed": headroom >= reserve_mb, "headroom_mb": round(headroom, 1),
            "required_mb": reserve_mb, "reason": "ready" if headroom >= reserve_mb else "memory pressure"}


_OPTIONAL_LOCK, _OPTIONAL_HERE = threading.Lock(), threading.local()
_OPTIONAL_RESERVED = 0


def _optional_check(reserve_mb, claim):
    global _OPTIONAL_RESERVED
    # A worker may check again after a wait or call another helper. Charge that thread's
    # largest request only once. Other threads must fit alongside every outstanding claim.
    own = getattr(_OPTIONAL_HERE, "mb", 0)
    extra = max(0, reserve_mb - own)
    with _OPTIONAL_LOCK:
        room = worker_headroom(process_memory(), _OPTIONAL_RESERVED + extra)["allowed"]
        if room and claim:
            _OPTIONAL_RESERVED += extra
            _OPTIONAL_HERE.mb = own + extra
    return room, extra


def optional_room(reserve_mb=350):
    """A fresh, non-reserving check for optional work in this process. No sleeping or queuing."""
    return _optional_check(reserve_mb, False)[0]


@contextmanager
def optional_turn(reserve_mb=350):
    """Share in-process headroom across optional jobs. On False, skip until the next normal pass."""
    global _OPTIONAL_RESERVED
    allowed, extra = _optional_check(reserve_mb, True)
    try:
        yield allowed
    finally:
        if allowed:
            with _OPTIONAL_LOCK:
                _OPTIONAL_RESERVED -= extra
                _OPTIONAL_HERE.mb -= extra


@contextmanager
def held_room(mb):
    """Count `mb` of a turn that goes on with less room than it was admitted with. No check: the larger admission was the check."""
    global _OPTIONAL_RESERVED
    with _OPTIONAL_LOCK:
        _OPTIONAL_RESERVED += mb
        _OPTIONAL_HERE.mb = getattr(_OPTIONAL_HERE, "mb", 0) + mb
    try:
        yield
    finally:
        with _OPTIONAL_LOCK:
            _OPTIONAL_RESERVED -= mb
            _OPTIONAL_HERE.mb -= mb


def must_yield(memory):
    """True while a running job that can repeat its work has to stop: process memory passed 90% of the limit."""
    limit, held = memory.get("container_limit_mb"), held_mb(memory)
    return bool(limit and held is not None and by_held() and held > limit * STOP_SHARE)


# ---------------------------------------------------------------------------------------------- one helper job at a time
# 2026-12-23: the learning child (504 MB), the LoL rebuild (1,031 MB), the Dota pass (450 MB) and the lpf-1 child (300 MB) each had
# its own timer and nothing kept them apart; every time the site ran out of memory two of them were at their peak together. Now one
# file lock on the data disk is the TURN: a job runs while it holds it, the others wait (they never drop their work). The kernel
# releases the lock when the last process holding it ends, so a killed or crashed holder can never block the others. A child gets the
# same open lock (pass_fds): it stays held until the job itself is gone, also when the process that started it dies first.
#
# A job that waited its maximum may start beside the running one, but only when there is clearly room: its own peak and the whole
# expected peak of everything running still fit under 88%. An urgent job (members see its result) goes before the others: they do
# not start while one waits, and the learning cycle, which repeats its work, ends when an urgent job has waited its maximum.
#
# One small state file per job (written only by the process that runs or waits; the lock stays the truth) shows who runs, who waits
# since when and the last durations: /health "memory" -> "jobs" (admin) and /admin/memprof.json?action=jobs. SCOUT_ONE_JOB=0 = off, as before.
UNKNOWN_MB = 600                       # expected peak of a holder that left no state
BEAT_S, BEAT_OLD_S = 20, 150          # a waiting job renews its file this often / its wait no longer counts when it is older
FORGET_S = 900
_WAITS, _JOBS_LOCK = {}, threading.Lock()


def one_job():
    return os.environ.get("SCOUT_ONE_JOB", "1") != "0"


def jobs_dir():
    own = os.environ.get("SCOUT_JOBS_DIR")                 # the tests' own folder
    return Path(own) if own else Path(os.environ.get("CS2_DATA_DIR") or Path(__file__).resolve().parent) / ".cache" / "jobs"


def _born(pid):
    """The start mark of a process (a pid is used again after a restart); None = no such process, 0 = not known here."""
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)[1].split()
        return None if fields[0] in ("Z", "X") else int(fields[19])     # Z: it has ended, only nobody has collected it yet
    except (OSError, ValueError, IndexError, TypeError, OverflowError):
        if os.path.isdir("/proc/self"):
            return None
    return 0 if pid else None


STATES = ("running", "waiting", "idle", "ended")
_NUMBERS = ("pid", "born", "child", "child_born", "since", "beat", "peak_mb", "max_wait_s", "runs", "longest_s", "longest_wait_s")


def _read_job(path):
    """One job's state file, or {}. A field of another type than this program writes is left out: the files stay on the data disk
    over a restart, so one odd file must never stop a job (or keep the turn) for good. The next write replaces it."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(doc, dict):
        return {}
    for k in _NUMBERS:
        v = doc.get(k)
        if v is not None and not (isinstance(v, (int, float)) and abs(v) < 1e15):     # nan and inf are no numbers either
            del doc[k]
    if doc.get("state") not in STATES:
        doc.pop("state", None)
    if not isinstance(doc.get("reason") or "", str):
        del doc["reason"]
    return doc


def _write_job(name, **new):
    """Best effort: a full disk never stops a job. -> True when it is written."""
    path, tmp = jobs_dir() / f"{name}.json", None
    try:
        doc = dict(_read_job(path), name=name, pid=os.getpid(), born=_born(os.getpid()), **new)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp is not None:
            _remove(tmp)                               # half a file
        return False


def _remove(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def jobs(now=None):
    """{name: state} of every helper job. A state left by a process that is gone reads "ended", a wait nobody renews "idle". A file
    without a known state says nothing about its job and is left out."""
    now, out = time.time() if now is None else now, {}
    try:
        files = sorted(jobs_dir().glob("*.json"))
    except OSError:
        return out
    for path in files:
        doc = _read_job(path)
        state = doc.get("state")
        if state is None or not doc.get("name"):
            continue
        doc["name"] = path.stem                        # the file's own name: _write_job makes one from the other
        pid = doc.get("child") or doc.get("pid")
        born = doc.get("child_born") if doc.get("child") else doc.get("born")
        alive = pid and _born(pid) is not None and _born(pid) == (born or 0)
        if state == "running" and not alive:
            doc["state"] = "ended"
        elif state == "waiting" and (not alive or abs(now - (doc.get("beat") or 0)) > BEAT_OLD_S):
            doc["state"] = "idle"
        if doc["state"] in ("running", "waiting") and doc.get("since"):
            doc["for_s"] = round(max(0, now - doc["since"]), 1)
        out[doc["name"]] = doc
    return out


def urgent_overdue(now=None):
    """The name of an urgent job that has waited its maximum (its result is about to be too old), or None."""
    for name, doc in jobs(now).items():
        if doc["state"] == "waiting" and doc.get("urgent") and doc.get("for_s", 0) >= (doc.get("max_wait_s") or 0):
            return name
    return None


def _flock(path):
    """-> (open file or None, True when somebody else holds it)."""
    fh = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a+b")
    except OSError:
        return None, False                             # no lock possible (disk): never a reason to stop working
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh, False
    except OSError:
        fh.close()
        return None, True


class Turn:
    """A job's permission to run. how: turn (holds the lock) / beside (waited its maximum, clearly room) / late (urgent, see
    take_turn) / free (switched off or no lock possible)."""

    def __init__(self, name, how, fh=None, waited_s=0.0, now=None, says=None):
        self.name, self.how, self.fh, self.waited_s = name, how, fh, waited_s
        self.says = says or {}                         # what its state file says while it runs
        self.started = time.time() if now is None else now
        self.outcome, self.done = "done", False

    def popen(self):
        """Keyword arguments for subprocess: the child holds the turn too."""
        return {"pass_fds": (self.fh.fileno(),)} if self.fh is not None and os.name == "posix" else {}

    def child(self, pid):
        if self.how != "free" and not self.done:       # the whole state: on a full disk the one at the start was not written
            _write_job(self.name, **self.says, child=pid, child_born=_born(pid))

    def release(self, now=None):
        if self.done:
            return
        self.done = True
        now = time.time() if now is None else now
        try:
            self._say_idle(now)
        finally:                                       # whatever happens to the state file, the turn itself is given back
            self._unlock()

    def _say_idle(self, now):
        if self.how != "free":
            last = {"started": round(self.started, 1), "seconds": round(now - self.started, 1),
                    "waited_s": round(self.waited_s, 1), "how": self.how, "outcome": self.outcome}
            old = _read_job(jobs_dir() / f"{self.name}.json")
            if not _write_job(self.name, state="idle", since=None, reason=None, child=None, last=last,
                              runs=(old.get("runs") or 0) + 1, longest_s=max(old.get("longest_s") or 0, last["seconds"]),
                              longest_wait_s=max(old.get("longest_wait_s") or 0, last["waited_s"])):
                _remove(jobs_dir() / f"{self.name}.json")      # full disk: no state is better than one that says it still runs

    def _unlock(self):
        if self.fh is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            finally:
                self.fh.close()


def take_turn(name, peak_mb, max_wait_s=600, urgent=False, late_s=None, now=None):
    """The turn for job `name` now, or None: it waits - ask again soon, the wait is remembered. Never blocks.

    peak_mb 0 = the caller checks the memory itself. After max_wait_s the job may start beside the running one when there is
    clearly room. late_s (urgent only): after this long it starts in any case, as every job did before (lpf-1: without its answer a
    new LoL line would get another model's grade)."""
    if not one_job():
        return Turn(name, "free", now=now)
    now = time.time() if now is None else now
    with _JOBS_LOCK:
        wait = _WAITS.get(name)
        if wait and now - wait["asked"] > FORGET_S:        # it stopped asking long ago (its work went away): a new wait
            wait = _WAITS.pop(name) and None
    waited = now - wait["since"] if wait else 0.0
    try:
        others = {k: v for k, v in jobs(now).items() if k != name}
    except Exception:                                      # noqa: BLE001 - no state can be read: the lock alone decides
        others = {}
    running = [v for v in others.values() if v["state"] == "running"]
    reason, how = None, "turn"
    fh, busy = None, False
    first = None if urgent else next((k for k, v in others.items() if v["state"] == "waiting" and v.get("urgent")), None)
    if first and waited < max_wait_s:
        reason = f"after {first}"
    else:
        fh, busy = _flock(jobs_dir() / "turn.lock")
        if fh is None and not busy:
            how = "free"
        elif fh is not None:                               # nobody holds the turn: a job that ran with it is over, whatever its file says
            running = [v for v in running if v.get("reason") in ("beside", "late")]
        if busy or running:                                # `running` with the lock free: one that started beside another
            who = ", ".join(v["name"] for v in running) or "another job"
            if waited < max_wait_s:
                reason = who
            elif not room_for(peak_mb + (sum(v.get("peak_mb") or 0 for v in running) or UNKNOWN_MB))["allowed"]:
                reason = f"{who}, no room beside it"
            else:
                how = "beside"
        elif peak_mb and not room_for(peak_mb)["allowed"]:
            reason = "memory"
        if reason and urgent and late_s is not None and waited >= late_s:
            reason, how = None, "late"
    if reason:
        if fh is not None:
            Turn(name, "free", fh).release()
        with _JOBS_LOCK:
            wait = _WAITS.setdefault(name, {"since": now, "beat": 0.0})
            wait["asked"] = now
            beat, wait["beat"] = wait["beat"], now if now - wait["beat"] >= BEAT_S else wait["beat"]
        if now - beat >= BEAT_S:
            _write_job(name, state="waiting", since=wait["since"], beat=now, reason=reason, peak_mb=peak_mb, urgent=urgent,
                       max_wait_s=max_wait_s, child=None)
        return None
    with _JOBS_LOCK:
        _WAITS.pop(name, None)
    says = dict(state="running", since=now, reason=how, peak_mb=peak_mb, urgent=urgent, max_wait_s=max_wait_s)
    if how != "free":
        _write_job(name, **says, child=None)
    return Turn(name, how, fh, waited, now, says)


def room_for(mb):
    return worker_headroom(process_memory(), reserve_mb=mb)


@contextmanager
def job(name, peak_mb, max_wait_s=600, give_up_s=None, poll_s=5, sleep=time.sleep, clock=time.time, **kw):
    """with job("veto-table", 200) as turn: waits (this thread) and yields the Turn, or None after give_up_s without one."""
    t0 = clock()
    while True:
        turn = take_turn(name, peak_mb, max_wait_s, now=clock(), **kw)
        if turn is not None or (give_up_s is not None and clock() - t0 >= give_up_s):
            break
        sleep(poll_s)
    try:
        yield turn
    except BaseException:
        if turn is not None:
            turn.outcome = "failed"
        raise
    finally:
        if turn is not None:
            turn.release(clock())


def run_child(cmd, timeout, turn=None, stop=None, every=5, cwd=None, env=None):
    """subprocess.run(capture_output=True, text=True) that looks every few seconds whether the job has to end: stop() -> a
    reason, or None. -> returncode, stdout, stderr, stopped, seconds. A timeout raises subprocess.TimeoutExpired as run() does."""
    t0 = time.time()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=cwd, env=env,
                             **(turn.popen() if turn is not None else {}))
        why = None
        try:
            if turn is not None:
                turn.child(p.pid)
            while True:
                left = timeout - (time.time() - t0)
                if left <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                try:
                    p.wait(timeout=min(every, left))
                    break
                except subprocess.TimeoutExpired:
                    why = stop() if stop else None
                    if why:
                        break
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        if turn is not None and why:
            turn.outcome = f"stopped: {why}"
        texts = []
        for fh in (out, err):
            fh.seek(0)
            texts.append(fh.read().decode("utf-8", "replace"))
    return SimpleNamespace(returncode=p.returncode, stdout=texts[0], stderr=texts[1], stopped=why, seconds=round(time.time() - t0, 1))


# memory.stat fields reported beside anon / file (cgroup v2 names, v1 names where they differ) - what part of the page cache
# can be dropped at once (inactive, clean) and what cannot (dirty / under writeback, shared memory, kernel memory)
_DETAIL = (("active_file", "active_file"), ("inactive_file", "inactive_file"), ("file_dirty", "dirty"), ("dirty", "dirty"),
           ("file_writeback", "writeback"), ("writeback", "writeback"), ("shmem", "shmem"), ("slab_reclaimable", "slab_reclaimable"),
           ("slab_unreclaimable", "slab_unreclaimable"), ("sock", "sock"), ("kernel", "kernel"))


def _cgroup_extra(base, v2, out):
    """The container's true peak, how often it reached its limit, and memory-pressure stall time (2026-10-18: a 2,100 MB
    total of a 2,147 MB limit - is the page cache being reclaimed at the limit, and does that stall the processes?)."""
    try:
        out["container_peak_mb"] = round(int(open(os.path.join(base, "memory.peak" if v2 else "memory.max_usage_in_bytes")).read()) / 1e6, 1)
    except (OSError, ValueError):
        pass
    try:
        if v2:      # low / high / max = times usage hit that boundary (max: the kernel had to reclaim at the limit); oom_kill
            out["container_events"] = {k: int(v) for k, v in (l.split() for l in open(os.path.join(base, "memory.events")) if len(l.split()) == 2)}
        else:
            out["container_events"] = {"failcnt": int(open(os.path.join(base, "memory.failcnt")).read())}
    except (OSError, ValueError):
        pass
    try:            # pressure stall information: share of time some / all tasks waited on memory (avg over 10 s / 60 s / 300 s)
        ps = {}
        for line in open(os.path.join(base, "memory.pressure")):
            kind, *kv = line.split()
            for x in kv:
                k, v = x.split("=")
                if k in ("avg10", "avg60", "avg300"):
                    ps[f"{kind}_{k}"] = float(v)
        out["container_pressure"] = ps
    except (OSError, ValueError):
        pass


def process_memory():
    """{"server_rss_mb", "container_mb", "container_limit_mb", "container_anon_mb", "container_file_cache_mb",
    "container_detail_mb", "container_peak_mb", "container_events", "container_pressure"} - the whole container (cgroup) as
    Render counts it, not only this process. The page cache is not guaranteed headroom: dirty pages, pages under writeback
    and shared memory cannot be dropped at once."""
    out = {}
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["server_rss_mb"] = round(int(line.split()[1]) / 1024, 1)
    except OSError:
        try:
            import psutil
            out["server_rss_mb"] = round(psutil.Process().memory_info().rss / 1e6, 1)
        except Exception:
            pass
    for cur, lim in (("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
                     ("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes")):
        try:
            out["container_mb"] = round(int(open(cur).read().strip()) / 1e6, 1)
            v = open(lim).read().strip()
            out["container_limit_mb"] = None if v == "max" else round(int(v) / 1e6, 1)
            try:                                      # anon = process memory; file = page cache (only partly reclaimable)
                st = dict(l.split() for l in open(os.path.join(os.path.dirname(cur), "memory.stat")) if len(l.split()) == 2)
                for k, name in (("anon", "container_anon_mb"), ("file", "container_file_cache_mb"), ("rss", "container_anon_mb"),
                                ("cache", "container_file_cache_mb")):
                    if k in st and name not in out:
                        out[name] = round(int(st[k]) / 1e6, 1)
                det = {}
                for k, name in _DETAIL:
                    if k in st and name not in det:
                        det[name] = round(int(st[k]) / 1e6, 1)
                out["container_detail_mb"] = det
            except (OSError, ValueError):
                pass
            _cgroup_extra(os.path.dirname(cur), cur.endswith("memory.current"), out)
            break
        except (OSError, ValueError):
            continue
    return out


def rss_of(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        return None


def processes():
    """Resident memory of every process in the container by role: web (this process), lol (the LoL worker), learning (the
    learning cycle's child), other. Linux /proc only; {} elsewhere."""
    out, me = {}, os.getpid()
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return out
    for d in pids:
        try:
            cmd = open(f"/proc/{d}/cmdline", "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        rss = rss_of(int(d))
        if not rss:
            continue
        role = ("web" if int(d) == me else "lol" if "lol.center.worker" in cmd else "learning" if "learning.py" in cmd
                else "dota" if "dota_forecast_worker" in cmd else "other")
        out[role] = round(out.get(role, 0) + rss, 1)
    return out


# One compact sample a minute for the last 24 h, kept in the server itself (2026-10-18: the observation of a rebuild's
# memory must not depend on someone polling /health at the right minute) + the highest total / process memory seen.
HISTORY = deque(maxlen=1440)
PEAK = {}
_PRESSURE_KEYS = ("at", "held", "limit", "total", "anon", "file", "inactive_file", "dirty", "max_events",
                  "full_avg60", "rss_web", "rss_lol", "rss_learning", "rss_dota", "rss_other", "reserved")


def _pressure_row(row):
    """Explicitly numeric fields only, both before writing and after reading the persistent disk."""
    return {k: row[k] for k in _PRESSURE_KEYS if type(row.get(k)) in (int, float) and 0 <= row[k] < 10**14}


def pressure_history():
    """Owner diagnostics only. Never replay pre-restart pressure as a current measurement."""
    try:
        with (jobs_dir() / "pressure.sample").open("rb") as fh:
            raw = fh.read(8193)
        records = json.loads(raw) if len(raw) <= 8192 else []
        if not isinstance(records, list):
            return []
        now = int(time.time())
        rows = (_pressure_row(r) for r in records[-8:] if isinstance(r, dict))
        return [r for r in rows if now - 86400 <= r.get("at", -1) <= now and r.get("limit") and r.get("held")]
    except (OSError, ValueError, RecursionError):
        return []


def _record_pressure(s, limit):
    """Single writer, at most once a minute. Keep the most severe reading and seven recent ones."""
    if not limit or s.get("held") is None or s["held"] < 0.80 * limit:
        return
    tmp = None
    try:
        path = jobs_dir() / "pressure.sample"           # outside the *.json job registry
        rows = pressure_history()
        rows.append(_pressure_row(dict(s, at=int(time.time()), limit=limit, reserved=_OPTIONAL_RESERVED)))
        if len(rows) > 8:
            worst = max(rows, key=lambda r: r["held"] / r["limit"])
            rows = rows[-8:] if worst in rows[-8:] else [worst] + rows[-7:]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        if tmp is not None:
            _remove(tmp)                               # diagnostic failures never stop sampling or trims


def sample():
    m = process_memory()
    s = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "total": m.get("container_mb"), "anon": m.get("container_anon_mb"),
         "file": m.get("container_file_cache_mb"), "dirty": (m.get("container_detail_mb") or {}).get("dirty"),
         "inactive_file": (m.get("container_detail_mb") or {}).get("inactive_file"), "peak": m.get("container_peak_mb"),
         "max_events": (m.get("container_events") or {}).get("max"), "full_avg60": (m.get("container_pressure") or {}).get("full_avg60")}
    s["held"] = held_mb(m)
    s.update({f"rss_{k}": v for k, v in processes().items()})
    HISTORY.append(s)
    for k in ("total", "anon"):
        if s.get(k) is not None and s[k] > (PEAK.get(k) or {}).get("mb", -1.0):
            PEAK[k] = {"mb": s[k], "at": s["t"]}
    _record_pressure(s, m.get("container_limit_mb"))
    return s


ALLOC = {"arena_max": None, "trims": 0, "last_trim_freed_mb": None, "platform": None}


def tune_allocator(arenas=2, trim_every=60):
    """glibc malloc on Linux (Render): many threads each get their own malloc arena, and memory freed by the bounded
    caches stays in those arenas instead of returning to the OS - the process's resident memory kept climbing while
    every cache stayed at its budget (2026-10-18 measurements). Cap the arenas (before the server's threads start) and
    hand freed memory back every `trim_every` seconds. No-op off Linux/glibc. Changes no data and no computation."""
    import ctypes
    try:
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        ALLOC["platform"] = "no glibc - not tuned"
        return False
    M_ARENA_MAX = -8
    ALLOC["arena_max"] = arenas if libc.mallopt(M_ARENA_MAX, arenas) == 1 else None
    ALLOC["platform"] = "glibc"

    def trim():
        import short_turns
        while True:
            time.sleep(trim_every)
            try:
                sample()
            except Exception:                              # noqa: BLE001 - a measurement never stops the trims
                pass
            before = process_memory().get("server_rss_mb")
            try:                                           # reference cycles (failed futures, exceptions with tracebacks)
                ALLOC["gc_freed"] = short_turns.minute(before)
            except Exception:                              # noqa: BLE001 - never stops the trims
                pass
            libc.malloc_trim(0)
            after = process_memory().get("server_rss_mb")
            ALLOC["trims"] += 1
            if before is not None and after is not None:
                ALLOC["last_trim_freed_mb"] = round(before - after, 1)
    threading.Thread(target=trim, daemon=True, name="malloc-trim").start()
    return True
