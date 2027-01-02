"""What keeps this process busy, for the owner's admin page: /admin/memprof.json?action=cpu (Dec 23, 2026: one pass for the NBA board
took 17 s and the average answer a second, on two processors of which Python uses one at a time, and nothing said where the time went).

Once a second one thread reads how much processor time every thread has used (/proc/self/task, Linux) and, for the threads that were
really working, where in our own code they were. Answers add their time by route. Counts only: no member, address or search text.
Off with SCOUT_CPU_MAP=0."""
import collections
import os
import re
import sys
import threading
import time

import short_turns

STEP_S = 1.0
BUSY = 0.25                              # a thread counts as working from this share of the time between two looks
KEYS = 3000                              # different places in the code / routes remembered
SLOW_MS = 1500
HERE = os.path.dirname(os.path.abspath(__file__))
TICK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100

THREADS, CODE = collections.Counter(), collections.Counter()     # name -> seconds of processor time; "a < b < c" -> the same, sampled
DOING = collections.Counter()                                    # the innermost function, also of Python's own library -> the same
WAITS = collections.Counter()                                    # answers being made at a look: where they stood, working or waiting
LATE = collections.deque(maxlen=120)                             # per minute: how late a thread that only sleeps gets its turn
LATE_STEPS = (2, 5, 10, 20, 50, 100, 200, 500, 1000)             # ms
ROUTES, SLOW = {}, collections.deque(maxlen=120)                 # route -> [answers, ms, worst ms, over SLOW_MS, processor ms]
MINUTES = collections.deque(maxlen=120)
STATE = {"since": time.time(), "looks": 0, "errors": 0}
_LAST = {}


def on():
    return os.environ.get("SCOUT_CPU_MAP", "1").strip().lower() not in ("0", "false", "off", "no")


# ---- answers ----
_VALUE = re.compile(r"^[a-z0-9_]{1,16}$")


def route_of(command, raw):
    path, _, query = (raw or "").partition("?")
    parts = [("*" if len(p) > 24 or sum(c.isdigit() for c in p) > 3 else p) for p in path.split("/")[1:5]]
    out = f"{command or '?'} /" + "/".join(parts) + ("/..." if path.count("/") > 4 else "")
    for kv in query.split("&"):
        k, _, v = kv.partition("=")
        if k in ("sport", "book", "platform") and _VALUE.match(v):
            out += f" {v}"
    return out


def answer(command, raw, code, started, cpu=None):
    """One finished answer. Bounded, never raises: it runs in front of every answer the site gives."""
    try:
        ms, route = (time.time() - started) * 1000, route_of(command, raw)
        if route not in ROUTES and len(ROUTES) >= KEYS:
            route = "other"
        r = ROUTES.setdefault(route, [0, 0.0, 0.0, 0, 0.0])
        r[0] += 1
        r[1] += ms
        r[2] = max(r[2], ms)
        r[4] += cpu or 0.0
        if ms >= SLOW_MS:
            r[3] += 1
            SLOW.append((time.strftime("%H:%M:%SZ", time.gmtime()), route, code, round(ms), round(cpu) if cpu is not None else None))
    except Exception:                                    # noqa: BLE001 - counting never breaks an answer
        pass


# ---- threads ----
def kind(name):
    if "process_request_thread" in name:
        return "answers"
    return re.sub(r"\d+", "#", name)


def task_times(root="/proc/self/task"):
    """{thread id: seconds of processor time so far}; {} where the system does not say."""
    out = {}
    try:
        ids = os.listdir(root)
    except OSError:
        return out
    for tid in ids:
        try:
            with open(f"{root}/{tid}/stat", "rb") as f:
                x = f.read().rpartition(b")")[2].split()
            out[int(tid)] = (int(x[11]) + int(x[12])) / TICK
        except (OSError, ValueError, IndexError):        # it ended between the two reads
            continue
    return out


PROCESS = None                           # the key of the whole process's time beside the threads' own


def _thread_clock(tid):
    """The kernel's own clock of one thread of this process (Linux: pthread_getcpuclockid's number for it)."""
    return (~tid << 3) | 6


def clock_times(threads=None):
    """task_times() from those clocks, one short call per thread. A file per thread gave the interpreter away three times each, and
    with a hundred threads beside working ones a look took .96 s and 39 ms of processor time, every second (live, Jan 2 2027).
    {} where there are no such clocks: then the files are read. The process's whole time is under PROCESS."""
    if not sys.platform.startswith("linux") or os.environ.get("SCOUT_CPU_CLOCKS_0102", "1") == "0":
        return {}
    out, read = {}, time.clock_gettime
    for t in threading.enumerate() if threads is None else threads:
        tid = t.native_id
        if tid:
            try:
                out[tid] = read(_thread_clock(tid))
            except OSError:                              # it ended just now
                continue
    if out:
        out[PROCESS] = time.process_time()
    return out


def innermost(frame):
    """The function a working thread was in, whoever wrote it: json's decoder and gzip hide behind the caller of ours."""
    if frame is None:
        return "-"
    name = os.path.basename(frame.f_code.co_filename)
    parent = os.path.basename(os.path.dirname(frame.f_code.co_filename))
    return f"{parent}/{name[:-3] if name.endswith('.py') else name}.{frame.f_code.co_name}"


def place(frame, deep=3):
    """Where a thread is in our own code: the innermost function of ours and up to two of ours that called it."""
    out = []
    while frame is not None and len(out) < deep:
        code = frame.f_code
        if code.co_filename.startswith(HERE) and "site-packages" not in code.co_filename and code.co_filename != __file__:
            out.append(f"{os.path.basename(code.co_filename)[:-3]}.{code.co_name}")
        frame = frame.f_back
    return " < ".join(out)


def answering(frame):
    """Is this request thread making an answer (inside do_GET / do_POST), or waiting for its connection's next question?"""
    while frame is not None:
        if frame.f_code.co_name in ("do_GET", "do_POST", "do_HEAD"):
            return True
        frame = frame.f_back
    return False


def look(now=None, times=None, frames=None, threads=None):
    now = time.monotonic() if now is None else now
    times = (clock_times() or task_times()) if times is None else times
    before, was = _LAST.get("times"), _LAST.get("at")
    _LAST.update(times=times, at=now)
    if not times or before is None or now <= was:
        return
    who = {t.native_id: t for t in (threading.enumerate() if threads is None else threads)}
    if frames is None:
        frames = sys._current_frames()
        # Our own frame points back to this dict. Keeping it would pin every
        # sampled request and board until cyclic GC, even after all have ended.
        frames.pop(threading.get_ident(), None)
    spent = collections.Counter()
    for tid, s in times.items():
        if tid is PROCESS:
            continue
        used = s - before.get(tid, 0.0)
        if used <= 0:
            continue
        t = who.get(tid)
        name = kind(t.name) if t is not None else "outside Python"
        spent[name] += used
        if t is not None and used >= BUSY * (now - was):
            at = f"{name}: {place(frames.get(t.ident)) or '-'}"
            CODE[at if at in CODE or len(CODE) < KEYS else "other"] += used
            what = innermost(frames.get(t.ident))
            if what not in ("cpumap", "-"):
                DOING[what if what in DOING or len(DOING) < KEYS else "other"] += used
    if PROCESS in times and PROCESS in before:           # what no living thread of Python accounts for
        rest = times[PROCESS] - before[PROCESS] - sum(spent.values())
        if rest > 0.001:
            spent["ended or outside Python"] += rest
    for t in who.values():
        f = frames.get(t.ident)
        if f is not None and "process_request_thread" in t.name and answering(f):
            at = f"{innermost(f)} | {place(f, 4)}"
            WAITS[at if at in WAITS or len(WAITS) < KEYS else "other"] += 1
            STATE["answering"] = STATE.get("answering", 0) + 1
    THREADS.update(spent)
    STATE["looks"] += 1
    minute = time.strftime("%H:%M", time.gmtime())
    if not MINUTES or MINUTES[-1]["at"] != minute:
        MINUTES.append({"at": minute, "s": 0.0, "by": collections.Counter()})
    MINUTES[-1]["s"] += sum(spent.values())
    MINUTES[-1]["by"].update(spent)


def late(ms, minute=None):
    """One turn that came this many ms after it was due: the wait every answer meets each time it needs the interpreter."""
    minute = minute or time.strftime("%H:%M", time.gmtime())
    if not LATE or LATE[-1]["at"] != minute:
        LATE.append({"at": minute, "n": 0, "ms": 0.0, "worst": 0.0, "steps": [0] * (len(LATE_STEPS) + 1)})
    m = LATE[-1]
    m["n"] += 1
    m["ms"] += ms
    m["worst"] = max(m["worst"], ms)
    m["steps"][next((i for i, s in enumerate(LATE_STEPS) if ms < s), len(LATE_STEPS))] += 1


def turns_forever(step=0.05, sleep=time.sleep, clock=time.perf_counter):
    if not on():
        return
    while True:
        due = clock() + step
        sleep(step)
        late(max(0.0, (clock() - due) * 1000))


def container(root="/sys/fs/cgroup"):
    """Processor time of the whole container (this process and its helpers) and how often it was held back."""
    try:
        with open(f"{root}/cpu.stat") as f:
            d = dict(x.split() for x in f if len(x.split()) == 2)
        out = {"used_s": round(int(d.get("usage_usec", 0)) / 1e6), "held_back_s": round(int(d.get("throttled_usec", 0)) / 1e6, 1),
               "held_back_times": int(d.get("nr_throttled", 0)), "periods": int(d.get("nr_periods", 0))}
        with open(f"{root}/cpu.max") as f:
            quota, period = f.read().split()
        return dict(out, processors=None if quota == "max" else round(int(quota) / int(period), 2), waited=pressure(root), faults=faults())
    except (OSError, ValueError):
        return None


def pressure(root="/sys/fs/cgroup"):
    """Linux's own answer to "what do programs here wait for": share of the last minute (%) in which at least one / every program stood
    still for a processor, for memory or for the disk, and the seconds so far."""
    out = {}
    for what in ("cpu", "memory", "io"):
        try:
            with open(f"{root}/{what}.pressure") as f:
                for line in f:
                    kind_, *kv = line.split()
                    d = dict(x.split("=") for x in kv)
                    out[f"{what}_{kind_}"] = {"minute": float(d["avg60"]), "s": round(int(d["total"]) / 1e6, 1)}
        except (OSError, ValueError, KeyError):
            continue
    return out


def faults(path="/proc/self/stat"):
    """Pages this process had to read back from the disk since its start (major faults): many = memory is too short."""
    try:
        with open(path, "rb") as f:
            return int(f.read().rpartition(b")")[2].split()[9])
    except (OSError, ValueError, IndexError):
        return None


def view(top=60):
    up = max(1.0, time.time() - STATE["since"])
    # Writers publish a new route/minute before its first increment. Skip
    # incomplete rows, and sort snapshots rather than iterating live counters.
    threads = THREADS.copy()
    total = sum(threads.values())
    counts = [(key, tuple(r)) for key, r in ROUTES.copy().items() if r[0]]
    routes = sorted(counts, key=lambda x: -x[1][1])[:top]
    return {"on": on(), "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(STATE["since"])), "up_s": round(up), "looks": STATE["looks"],
            "errors": STATE["errors"], "processors_used": round(total / up, 2), "container": container(),
            "threads": [[k, round(v, 1), round(100 * v / total, 1)] for k, v in threads.most_common(40)] if total else [],
            "code": [[k, round(v, 1)] for k, v in CODE.copy().most_common(2 * top)],
            "doing": [[k, round(v, 1)] for k, v in DOING.copy().most_common(top)],
            "answers_stand_at": {"seen": STATE.get("answering", 0), "places": [[k, n] for k, n in WAITS.copy().most_common(top)]},
            "late": {"under_ms": LATE_STEPS, "minutes": [{"at": m["at"], "turns": m["n"], "mean_ms": round(m["ms"] / m["n"], 1),
                                                          "worst_ms": round(m["worst"]), "steps": list(m["steps"])} for m in list(LATE)[-60:] if m["n"]]},
            "minutes": [{"at": m["at"], "s": round(m["s"], 1), "by": [[k, round(v, 1)] for k, v in m["by"].copy().most_common(6)]}
                        for m in list(MINUTES)[-40:]],
            "routes": [{"route": k, "answers": n, "mean_ms": round(ms / n), "worst_ms": round(worst), "over_1500_ms": slow, "cpu_ms": round(c / n, 1)}
                       for k, (n, ms, worst, slow, c) in routes],
            "slow": list(SLOW)[-60:], "turns": short_turns.stats()}


def run_forever(sleep=time.sleep):
    if not on() or not task_times():
        return
    threading.Thread(target=turns_forever, daemon=True, name="cpu-turns").start()
    while True:
        sleep(STEP_S)
        try:
            look()
        except Exception:                                # noqa: BLE001 - one look less
            STATE["errors"] += 1
