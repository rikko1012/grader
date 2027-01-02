"""turns-1223 (SCOUT_TURNS, default on; "0" = as before): no thread of the site holds all the others up for a second.

Python runs one thread at a time. Two things made members' small answers wait (cpu page, "late", Dec 23 2026: two to ten times a
minute a 50 ms sleeper came back more than a second late):

1. The collector for reference cycles looked through every object of the process, over and over: two million lists and dicts are 1.1 s
   per pass in which nothing else runs, and every new board brought the next pass. Now everything that is there once a minute is put
   aside (gc.freeze) and a pass looks only at what is new since then. Everything is looked through once an hour, or when the process has
   grown by GROWN_MB since the last time (not more often than every five minutes, as it was done until now): a cycle that was put
   aside alive cannot hold a board for ever.
2. A thread that computes gives its turn away only after 5 ms, and an answer beside it asks for a turn hundreds of times. On the
   server's own system the same answer took 3.5 s beside a board build with 5 ms and .65 s with half a millisecond.

3. (Jan 2, 2027) Between two minutes the collector still ran by itself after every 700 new objects: 105,000 passes in half an hour,
   173.9 s in which nothing else ran (about 120 s of it processor time), and what it found was next to nothing. A board being read or
   graded makes hundreds of thousands of objects that are all still in use. Now the minute's own pass looks for cycles, and by itself
   the collector comes only after YOUNG new objects, so that a burst inside one minute is still looked through.
   OFF since the same day unless SCOUT_GC_MINUTE_0102=1: live it halved the collector's time (114 s -> 63 s), but cycles then stood for
   up to a minute with the boards they held: the process swung between 2.4 and 3.4 GB (2.1 to 2.9 before) and boards were refused.

No data, grade or answer changes. minute() is called by membudget's trim thread once a minute; stats() is on the cpu page."""
import collections
import gc
import itertools
import os
import sys
import time
import types

INTERVAL_S = .0005
FULL_EVERY_S = 3600.0
FULL_APART_S = 300.0
GROWN_MB = 250.0
YOUNG = 200_000
PASSES = {g: {"passes": 0, "s": 0.0, "longest_ms": 0.0, "found": 0} for g in range(3)}
LOOK = {"asked": False, "at": None, "objects": None, "kinds": [], "makers": []}
STATE = {"started": 0.0, "full_at": 0.0, "full_mb": None, "full_ms": None, "fulls": 0, "found": 0, "aside": 0, "began": 0.0}


def on():
    return os.environ.get("SCOUT_TURNS", "1").strip().lower() not in ("0", "false", "off", "no")


def by_minute():
    return os.environ.get("SCOUT_GC_MINUTE_0102", "0").strip().lower() in ("1", "true", "on", "yes")


def _note(phase, info, clock=time.perf_counter):
    """The collector calls this before and after each pass: how long everybody stood still."""
    if phase == "start":
        STATE["began"] = clock()
        return
    s, x = clock() - STATE["began"], PASSES[info["generation"]]
    x["passes"] += 1
    x["s"] += s
    x["longest_ms"] = max(x["longest_ms"], s * 1000)
    x["found"] = x.get("found", 0) + info.get("collected", 0)


def start():
    """Once, before the server's threads start. -> True when the short turns are on."""
    if _note not in gc.callbacks:
        gc.callbacks.append(_note)
    STATE["started"] = STATE["full_at"] = time.time()
    if not on():
        return False
    sys.setswitchinterval(INTERVAL_S)
    young, middle, _ = gc.get_threshold()
    if by_minute():
        young, middle = YOUNG, 1_000_000
    gc.set_threshold(young, middle, 1_000_000)          # the oldest objects are looked through by minute() only
    return True


def _name(o):
    """What made this piece of garbage, None for the plain containers that hang on it. Only built-in kinds are asked for more than their
    class: a client's own object may answer any question with an error."""
    kind = type(o)
    if kind is types.FunctionType:
        return f"function {o.__module__}.{o.__qualname__}"
    if kind in (types.FrameType, types.GeneratorType):
        code = o.f_code if kind is types.FrameType else o.gi_code
        return f"{kind.__name__} {os.path.basename(code.co_filename)}:{code.co_qualname}"
    if kind is dict:                                     # a row of a board, by its first field names
        keys = list(itertools.islice(o, 6))
        return "dict " + ",".join(keys) if len(keys) > 2 and all(type(k) is str and len(k) < 24 and k.isidentifier() for k in keys) else None
    if issubclass(kind, BaseException):
        return f"error {kind.__name__}"
    return None if kind.__module__ in ("builtins", "collections") else f"object {kind.__module__}.{kind.__qualname__}"


def look():
    """An admin asks (memprof.json?action=cycles): the next full pass writes down what it frees, by its makers. That one pass takes
    twice as long. -> what the last such pass found."""
    LOOK["asked"] = True
    return dict(LOOK)


def _looked():
    """The full pass that an admin asked for. The names of functions, files and classes only, no values."""
    LOOK["asked"] = False
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        n = gc.collect()
    finally:
        gc.set_debug(0)
    try:
        kinds, names = collections.Counter(), collections.Counter()
        for o in gc.garbage:
            kinds[type(o).__name__] += 1
            try:
                name = _name(o)
            except Exception:                            # noqa: BLE001 - one odd object must not cost the report
                name = "not readable"
            if name:
                names[name] += 1
        LOOK.update(at=time.time(), objects=n, kinds=kinds.most_common(12), makers=names.most_common(150))
    finally:
        o = None
        gc.garbage.clear()
        gc.collect()
    return n


def full():
    """Everything, also what was put aside. -> objects freed."""
    t = time.perf_counter()
    gc.unfreeze()
    n = _looked() if LOOK["asked"] else gc.collect()
    STATE.update(full_ms=round((time.perf_counter() - t) * 1000), fulls=STATE["fulls"] + 1, found=STATE["found"] + n)
    return n


def minute(mb=None, now=None):
    """mb = what the process holds. -> objects freed. Off = a full pass every five minutes, as before."""
    now = time.time() if now is None else now
    since = now - STATE["full_at"]
    grown = mb is not None and STATE["full_mb"] is not None and mb - STATE["full_mb"] > GROWN_MB
    due = since >= (FULL_EVERY_S if on() else FULL_APART_S) or since >= FULL_APART_S and grown
    if due:
        n = full()
        # What it holds now is known a minute later. Growth counted from before the pass left the live site (Jan 2, 11:08Z) at 3.2 GB with
        # 1.4 million dead objects and five boards refused: cleaned at 3,058 MB to 2,274, it was not due again below 3,308.
        STATE.update(full_at=now, full_mb=None)
    elif on():
        n = gc.collect()                                 # what is new since the last minute, and is garbage by now
        STATE["found"] += n
    else:
        return 0
    if STATE["full_mb"] is None and not due:
        STATE["full_mb"] = mb
    if on():
        gc.freeze()
        STATE["aside"] = gc.get_freeze_count()
    return n


def stats():
    return {"on": on(), "threshold": list(gc.get_threshold()), "turn_ms": sys.getswitchinterval() * 1000, "passes": {str(g): {k: round(v, 2) for k, v in x.items()} for g, x in PASSES.items()},
            "put_aside": STATE["aside"], "freed": STATE["found"], "full": {"times": STATE["fulls"], "last_ms": STATE["full_ms"], "at_mb": STATE["full_mb"]}}
