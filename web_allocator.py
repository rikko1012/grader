"""memory-1225 (SCOUT_JEMALLOC, on unless "0"): the web process gives memory back when it is done with it.

Python keeps its small objects in blocks of 1 MB and can give a block back only when nothing in it is used any more. After several large
boards were made at the same moment almost every block still holds something, so the room stayed with the process for good: in the
measure (scripts/web_memory_bench.py) 1.7 to 1.8 GB stood there for 0.7 GB in use. The trim once a minute cannot reach those blocks.

jemalloc (a memory library from Debian, installed by the Dockerfile) keeps objects of one size together in pages of 4 KB and hands
empty pages back within seconds, in a thread of its own. Which library a program uses is decided before it starts, so start() starts
this same process once more (same number, same arguments) with the setting. It is asked for by the web process only and taken out of the
environment again at once: the helper processes (LoL, Dota, learning) keep the memory they were measured with.

A short trial process tries the library first, and without a good answer the site starts as before. Should the process crash later on
while it runs with the library, the crash is written down at that moment (faulthandler, CRASH) and the next starts leave the library alone
for a day (SCOUT_JEMALLOC_REST=0 = the note is not looked at): nobody has to turn a switch for the site to come back. Only a crash inside the program writes that note. A stop by Render and
a process the system ends because memory ran out leave none, so they never switch the library off. No data, grade or answer changes."""
import ctypes
import faulthandler
import os
import platform
import subprocess
import sys
import time

LIB = "/usr/lib/{}-linux-gnu/libjemalloc.so.2"
# two arenas are enough where one thread runs at a time; pages nobody uses go back after three seconds, by jemalloc's own thread.
# tcache_max: every thread keeps some freed pieces for itself, up to this size. With jemalloc's own 32 KB each open connection that had
# been given one answer held 300 KB while it waited for the next question (3,000 of them: 1 GB); with 1 KB it is 70 KB, at the same speed.
CONF = "background_thread:true,narenas:2,dirty_decay_ms:3000,muzzy_decay_ms:0,tcache_max:1024"
MARK = "SCOUT_JEMALLOC_STARTED"                 # "1" = this process was started again with it; a second time never happens
OURS = ("PYTHONMALLOC", "LD_PRELOAD", "MALLOC_CONF")
TRIAL = "import ctypes, json, sqlite3; v = ctypes.c_char_p(); n = ctypes.c_size_t(8); " \
        "assert ctypes.CDLL(None).mallctl(b'version', ctypes.byref(v), ctypes.byref(n), None, ctypes.c_size_t(0)) == 0; " \
        "x = [json.loads('[1.5, {\"a\": \"b\"}]') for _ in range(20000)]; print('good')"
CRASH, REST_S = "memory_library_crash.txt", 24 * 3600     # the note of a crash, in .cache on the data disk, and how long it counts
STATE = {"on": False, "why": "not asked"}
_KEPT = []                                      # the open note: faulthandler writes to its number, so it must stay open


def wanted(env=None, switch="SCOUT_JEMALLOC"):
    return (os.environ if env is None else env).get(switch, "1").strip().lower() not in ("0", "false", "off", "no")


def library():
    path = LIB.format(platform.machine())
    return path if sys.platform == "linux" and os.path.exists(path) else None


def _works(env, run=subprocess.run):
    try:
        r = run([sys.executable, "-c", TRIAL], env=env, capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and r.stdout.strip() == "good"
    except (OSError, subprocess.SubprocessError):
        return False


def _note(env):
    folder = env.get("CS2_DATA_DIR")
    return os.path.join(folder, ".cache", CRASH) if folder else None


def crashed(env, now=None):
    """What the last crash with the library left behind, None = there was none within a day."""
    try:
        path = _note(env) if wanted(env, "SCOUT_JEMALLOC_REST") else None
        if path is None or abs((time.time() if now is None else now) - os.path.getmtime(path)) >= REST_S:
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(4000).strip() or None         # empty: a process with the library began here and did not crash
    except OSError:
        return None


def _listen(env):
    """From here on a crash of this process is written down. Without a disk to write on it runs all the same."""
    try:
        path = _note(env)
        if path is not None:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            f = open(path, "w", encoding="utf-8")       # noqa: SIM115 - stays open as long as the process lives
            faulthandler.enable(file=f)
            _KEPT[:] = [f]
    except (OSError, ValueError, RuntimeError):
        pass


def start(env=None, run=subprocess.run, execve=os.execve):
    """The first thing the web process does, before any thread and any large import. Returns (or starts the process again)."""
    env = os.environ if env is None else env
    if env.pop(MARK, None):
        for k in OURS:                          # helper processes start as they always did
            env.pop(k, None)
        STATE.update(on=stats() is not None, why="started with it")
        _listen(env)
        return
    lib, crash = library(), crashed(env)
    if not wanted(env):
        STATE["why"] = "switched off"
    elif lib is None:
        STATE["why"] = "library not installed"
    elif any(env.get(k) for k in OURS):         # somebody chose another one by hand
        STATE["why"] = "another setting is there"
    elif crash:
        STATE["why"] = "it crashed with it less than a day ago"
        print("[memory] the last process crashed while it ran with the memory library: started as before for a day. " + crash, flush=True)
    else:
        new = dict(env, PYTHONMALLOC="malloc", LD_PRELOAD=lib, MALLOC_CONF=CONF)
        if not _works(new, run):
            STATE["why"] = "the trial did not work"
            print("[memory] the trial of the memory library did not work: started as before", flush=True)
            return
        try:
            sys.stdout.flush()
            sys.stderr.flush()
            execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], dict(new, **{MARK: "1"}))
        except OSError:
            STATE["why"] = "could not start again"


def stats():
    """jemalloc's own account in MB: in_use = what the program holds, pages = the pages it lies in, held =
    what the process has for it with the empty pages on their way back, own = the library's own lists. None = not in this process."""
    try:
        ctl = ctypes.CDLL(None).mallctl
    except (OSError, AttributeError, TypeError):            # TypeError: Windows
        return None
    now, size = ctypes.c_uint64(1), ctypes.c_size_t(8)
    if ctl(b"epoch", ctypes.byref(now), ctypes.byref(size), ctypes.byref(now), ctypes.c_size_t(8)):
        return None
    out = {}
    for name, key in ((b"stats.allocated", "in_use_mb"), (b"stats.active", "pages_mb"), (b"stats.resident", "held_mb"), (b"stats.metadata", "own_mb")):
        v, size = ctypes.c_size_t(0), ctypes.c_size_t(8)
        if ctl(name, ctypes.byref(v), ctypes.byref(size), None, ctypes.c_size_t(0)):
            return None
        out[key] = round(v.value / 1e6, 1)
    return out
