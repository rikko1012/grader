"""How much memory one large page build really takes (2027-01-02). Measures only: nothing is admitted or refused by these numbers.

membudget sets 440 / 650 / 210 MB aside for a build on top of what the running builds already use. Whether less would be safe can only
be said from real peaks. While a build runs alone, this process's own memory is read every STEP_S; the highest reading minus the one at
its start is its rise. A build that shared any moment with another one is counted but not measured: its rise can't be told apart.
Shown in /admin/memprof.json?action=history -> memory.large_builds.measured. SCOUT_BUILD_MEM_0102=0 = off."""
import os
import threading
from collections import deque

STEP_S, KEEP = 0.5, 200
_LOCK = threading.Lock()
_WAKE = threading.Event()
_RUNNING = {}                                     # token: {"label", "start", "peak", "alone"}
_ROWS = {}                                        # (kind, MB set aside): {"n", "shared", "rises"}
_THREAD = None


def on():
    return os.environ.get("SCOUT_BUILD_MEM_0102", "1").strip().lower() not in ("0", "off", "no", "false")


def rss_mb():
    """This process's resident memory in MB; None where the system doesn't say (Windows)."""
    try:
        with open("/proc/self/statm", "rb") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _look():
    now = rss_mb()
    if now is not None:
        with _LOCK:
            for r in _RUNNING.values():
                r["peak"] = max(r["peak"], now)


def _loop():
    while True:
        _WAKE.wait()
        _look()
        with _LOCK:
            if not _RUNNING:
                _WAKE.clear()
        threading.Event().wait(STEP_S)


def start(kind, reserve_mb):
    """-> a token for end(), or None when nothing is measured. Never raises."""
    global _THREAD
    try:
        now = rss_mb() if on() else None
        if now is None:
            return None
        token = object()
        with _LOCK:
            for r in _RUNNING.values():
                r["alone"] = False
            _RUNNING[token] = {"label": (str(kind), int(reserve_mb)), "start": now, "peak": now, "alone": len(_RUNNING) == 0}
            if _THREAD is None:
                _THREAD = threading.Thread(target=_loop, name="build-mem", daemon=True)
                _THREAD.start()
            _WAKE.set()
        return token
    except Exception:
        return None


def end(token):
    if token is None:
        return
    try:
        now = rss_mb()
        with _LOCK:
            r = _RUNNING.pop(token, None)
            if r is None:
                return
            row = _ROWS.setdefault(r["label"], {"n": 0, "shared": 0, "rises": deque(maxlen=KEEP)})
            row["n"] += 1
            if r["alone"]:
                row["rises"].append(max(r["peak"], now or 0) - r["start"])
            else:
                row["shared"] += 1
    except Exception:
        pass


def report():
    with _LOCK:
        rows = {k: (v["n"], v["shared"], sorted(v["rises"])) for k, v in _ROWS.items()}
    return {f"{kind} {mb}": {"builds": n, "shared": shared, "measured": len(v),
                             **({"median_mb": round(v[len(v) // 2]), "p95_mb": round(v[min(len(v) - 1, int(len(v) * .95))]),
                                 "max_mb": round(v[-1])} if v else {})}
            for (kind, mb), (n, shared, v) in sorted(rows.items())}
