"""memory-1225 (SCOUT_JEMALLOC, on unless "0"): the web process gives memory back when it is done with it.

Python keeps its small objects in blocks of 1 MB and can give a block back only when nothing in it is used any more. After several large
boards were made at the same moment almost every block still holds something, so the room stayed with the process for good: in the
measure (scripts/web_memory_bench.py) 1.7 to 1.8 GB stood there for 0.7 GB in use. The trim once a minute cannot reach those blocks.

jemalloc (a memory library from Debian, installed by the Dockerfile) keeps objects of one size together in pages of 4 KB and hands
empty pages back within seconds, in a thread of its own. Which library a program uses is decided before it starts, so start() starts
this same process once more (same number, same arguments) with the setting. It is asked for by the web process only and taken out of the
environment again at once: the helper processes (LoL, Dota, learning) keep the memory they were measured with.

Nothing can go wrong by it: a short trial process tries the library first, and without a good answer the site starts as before.
No data, grade or answer changes."""
import ctypes
import os
import platform
import subprocess
import sys

LIB = "/usr/lib/{}-linux-gnu/libjemalloc.so.2"
# two arenas are enough where one thread runs at a time; pages nobody uses go back after three seconds, by jemalloc's own thread
CONF = "background_thread:true,narenas:2,dirty_decay_ms:3000,muzzy_decay_ms:0"
MARK = "SCOUT_JEMALLOC_STARTED"                 # "1" = this process was started again with it; a second time never happens
OURS = ("PYTHONMALLOC", "LD_PRELOAD", "MALLOC_CONF")
TRIAL = "import ctypes, json, sqlite3; v = ctypes.c_char_p(); n = ctypes.c_size_t(8); " \
        "assert ctypes.CDLL(None).mallctl(b'version', ctypes.byref(v), ctypes.byref(n), None, ctypes.c_size_t(0)) == 0; " \
        "x = [json.loads('[1.5, {\"a\": \"b\"}]') for _ in range(20000)]; print('good')"
STATE = {"on": False, "why": "not asked"}


def wanted(env=None):
    return (os.environ if env is None else env).get("SCOUT_JEMALLOC", "1").strip().lower() not in ("0", "false", "off", "no")


def library():
    path = LIB.format(platform.machine())
    return path if sys.platform == "linux" and os.path.exists(path) else None


def _works(env, run=subprocess.run):
    try:
        r = run([sys.executable, "-c", TRIAL], env=env, capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and r.stdout.strip() == "good"
    except (OSError, subprocess.SubprocessError):
        return False


def start(env=None, run=subprocess.run, execve=os.execve):
    """The first thing the web process does, before any thread and any large import. Returns (or starts the process again)."""
    env = os.environ if env is None else env
    if env.pop(MARK, None):
        for k in OURS:                          # helper processes start as they always did
            env.pop(k, None)
        STATE.update(on=stats() is not None, why="started with it")
        return
    lib = library()
    if not wanted(env):
        STATE["why"] = "switched off"
    elif lib is None:
        STATE["why"] = "library not installed"
    elif any(env.get(k) for k in OURS):         # somebody chose another one by hand
        STATE["why"] = "another setting is there"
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
    """jemalloc's own account in MB: in_use = what the program holds, held = what the process has for it. None = not in this process."""
    try:
        ctl = ctypes.CDLL(None).mallctl
    except (OSError, AttributeError, TypeError):            # TypeError: Windows
        return None
    now, size = ctypes.c_uint64(1), ctypes.c_size_t(8)
    if ctl(b"epoch", ctypes.byref(now), ctypes.byref(size), ctypes.byref(now), ctypes.c_size_t(8)):
        return None
    out = {}
    for name, key in ((b"stats.allocated", "in_use_mb"), (b"stats.resident", "held_mb"), (b"stats.metadata", "own_mb")):
        v, size = ctypes.c_size_t(0), ctypes.c_size_t(8)
        if ctl(name, ctypes.byref(v), ctypes.byref(size), None, ctypes.c_size_t(0)):
            return None
        out[key] = round(v.value / 1e6, 1)
    return out
