"""Where this process's memory is, for the owner's admin page: /admin/memprof.json?action=map (Dec 23, 2026: the site ran out of
memory while its own list explained 0.4 GB of 2.4 GB, because the list skips every store with fewer than 50 entries, and the boards
are stores with one entry per sport).

Three views that check each other: the kernel's mappings by kind, what the allocator holds and how much of that is free, and a deep
size of every module-level store. Stores are judged by a sample of their entries, in a background thread that gives way to requests,
so a reading takes seconds and never holds the site. Read-only."""
import ctypes
import functools
import gc
import sys
import threading
import time

SAMPLE, MOST, TOTAL_S = 32, 40_000, 40.0          # entries judged per store, objects looked at per store, seconds for everything
STATE = {"running": False, "last": None}
_ONE = threading.Lock()
_LEAF = (int, float, complex, bool, type(None))
_SKIP = (type, type(sys), type(lambda: 0), type(len), type(sys._getframe()), threading.Thread, type(threading.Lock()), type(threading.RLock()),
         type((lambda: 0).__code__), staticmethod, classmethod, property)


class Walk:
    """Deep sizes that count an object once. `seen` is shared by all stores: a text two stores hold belongs to the first one."""

    def __init__(self, clock=time.monotonic, nap=time.sleep):
        self.seen, self.clock, self.nap, self.looked = set(), clock, nap, 0

    def size(self, o, most=MOST):
        self.left = most
        return self._size(o, 0)

    def _size(self, o, depth):
        if isinstance(o, _LEAF) or isinstance(o, _SKIP):
            return 0
        self.left -= 1
        self.looked += 1
        if self.looked % 1500 == 0:
            self.nap(0.002)                        # requests go first
        if self.left < 0 or depth > 14:
            return 0
        if isinstance(o, (str, bytes, bytearray)):
            n = sys.getsizeof(o)
            if n > 512:
                if id(o) in self.seen:
                    return 0
                self.seen.add(id(o))
            return n
        if id(o) in self.seen:
            return 0
        self.seen.add(id(o))
        own = sys.getsizeof(o, 64)
        if isinstance(o, memoryview):
            return own + self._size(o.obj, depth + 1)
        if hasattr(o, "nbytes") and hasattr(o, "base") and hasattr(o, "dtype"):        # numpy: a view owns nothing
            return own + (self._size(o.base, depth + 1) if o.base is not None else 0 if own >= o.nbytes else o.nbytes)
        for _ in range(3):                         # another thread may change it while it is read
            try:
                if isinstance(o, dict):
                    keys = list(o)
                    return own + self._many(keys, depth, lambda k: self._size(k, depth + 1) + self._size(o.get(k), depth + 1))
                if isinstance(o, (list, tuple, set, frozenset)) or type(o).__name__ == "deque":
                    return own + self._many(list(o), depth, lambda x: self._size(x, depth + 1))
                break
            except RuntimeError:
                continue
        inner = getattr(o, "__dict__", None)
        got = own + (self._size(inner, depth + 1) if isinstance(inner, dict) else 0)
        for c in type(o).__mro__:
            for name in (getattr(c, "__slots__", None) or ()):
                if isinstance(name, str) and name not in ("__dict__", "__weakref__"):
                    got += self._size(getattr(o, name, None), depth + 1)
        if type(o).__name__ in ("DataFrame", "Series"):
            try:
                got += int(getattr(o.memory_usage(deep=False), "sum", lambda: o.memory_usage(deep=False))())
            except Exception:                      # noqa: BLE001 - a frame that cannot tell its size counts as its shell
                pass
        return got

    def _many(self, items, depth, one):
        n = len(items)
        if n <= SAMPLE * 2:
            return sum(one(x) for x in items)
        step = n / SAMPLE
        return int(sum(one(items[int(i * step)]) for i in range(SAMPLE)) * step)


def _cache_of(f):
    """What functools.lru_cache keeps for a function (its keys and results), which no module dict shows."""
    own = getattr(f, "__dict__", None)
    return [x for x in gc.get_referents(f) if x is not own and not isinstance(x, _SKIP)]


def stores(base):
    """(name, object) of everything the app's own modules keep at module level."""
    out = []
    for mname, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", "") or ""
        if not f.startswith(base) or "site-packages" in f:
            continue
        for g, v in list(vars(mod).items()):
            if g.startswith("__") or isinstance(v, _LEAF):
                continue
            if isinstance(v, functools._lru_cache_wrapper):
                v = _cache_of(v)
            elif isinstance(v, type):              # what a class of ours keeps on itself
                if getattr(v, "__module__", None) == mod.__name__:
                    out += [(f"{mname}.{g}.{a}", x) for a, x in list(vars(v).items())
                            if not a.startswith("__") and isinstance(x, (dict, list, set, tuple, bytes, str))]
                continue
            elif isinstance(v, _SKIP):
                continue
            if v is not None:
                out.append((f"{mname}.{g}", v))
    return out


def parts(name, v):
    """A store with an entry per sport is told sport by sport."""
    if isinstance(v, dict) and 1 < len(v) <= 40:
        return [(f"{name}[{str(k)[:60]}]", x) for k, x in list(v.items())]
    return [(name, v)]


def holders(base, walk=None, top=60):
    walk, t0, rows, late = walk or Walk(), time.monotonic(), [], 0
    here = set(id(x) for x in (STATE, walk, walk.seen))
    for name, v in stores(base):
        if id(v) in here or name.startswith("memmap."):
            continue
        for n, x in parts(name, v):
            if time.monotonic() - t0 > TOTAL_S:
                late += 1
                continue
            try:
                mb = walk.size(x) / 1e6
            except Exception as e:                 # noqa: BLE001 - one odd object never ends the reading
                rows.append({"name": n, "mb": 0.0, "error": type(e).__name__})
                continue
            if mb >= 0.05 or walk.left < 0:
                rows.append({"name": n, "mb": round(mb, 1), "entries": len(x) if hasattr(x, "__len__") else None, "cut": walk.left < 0})
    mods = {}
    for r in rows:
        m = r["name"].split(".", 1)[0] if not r["name"].startswith(("lol.", "scout_flags.")) else ".".join(r["name"].split(".")[:3])
        mods[m] = round(mods.get(m, 0) + r["mb"], 1)
    return {"total_mb": round(sum(r["mb"] for r in rows), 1), "stores": sorted(rows, key=lambda r: -r["mb"])[:top],
            "modules": dict(sorted(mods.items(), key=lambda kv: -kv[1])[:40]), "not_reached": late, "took_s": round(time.monotonic() - t0, 1)}


def mappings():
    """Resident memory by kind of mapping (Linux): heap, anonymous, files, stacks, and the largest anonymous ones."""
    kinds, big = {}, []
    try:
        with open("/proc/self/smaps") as f:
            name, size = "", 0
            for line in f:
                head = line.split(None, 1)[0]
                if "-" in head and not head.endswith(":"):
                    cols = line.split(None, 5)
                    name = cols[5].strip() if len(cols) > 5 else ""
                    lo, hi = (int(x, 16) for x in head.split("-"))
                    size = (hi - lo) / 1e6
                elif line.startswith("Rss:"):
                    mb = int(line.split()[1]) * 1024 / 1e6
                    kind = "heap" if name == "[heap]" else "stack" if name.startswith("[stack") else "anonymous" if not name else \
                        "code and libraries" if ".so" in name or "/bin/" in name else "other files" if name.startswith("/") else name
                    k = kinds.setdefault(kind, {"mb": 0.0, "n": 0})
                    k["mb"] += mb
                    k["n"] += 1
                    if kind == "anonymous" and mb >= 8:
                        big.append((round(mb, 1), round(size, 1)))
    except OSError:
        return None
    return {"kinds": {k: {"mb": round(v["mb"], 1), "n": v["n"]} for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]["mb"])},
            "largest_anonymous": [{"rss_mb": a, "size_mb": b} for a, b in sorted(big, reverse=True)[:25]]}


def allocator():
    """What malloc took from the system, what is in use and what is free but not given back: the memory library's own account when the
    process runs with it (web_allocator), else glibc's (mallinfo2). With the library on glibc holds nothing, and its zeros looked like an answer."""
    import web_allocator
    own = web_allocator.stats()
    if own is not None:
        return {"told_by": "jemalloc", "in_use_mb": own["in_use_mb"], "free_mb": round(own["held_mb"] - own["in_use_mb"], 1), "jemalloc": dict(web_allocator.STATE, **own)}
    out = {"told_by": "glibc", "python_blocks": sys.getallocatedblocks()}
    try:
        libc = ctypes.CDLL("libc.so.6")

        class Info(ctypes.Structure):
            _fields_ = [(n, ctypes.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks", "uordblks",
                                                       "fordblks", "keepcost")]
        libc.mallinfo2.restype = Info
        i = libc.mallinfo2()
        out.update(heap_mb=round(i.arena / 1e6, 1), large_blocks=i.hblks, large_mb=round(i.hblkhd / 1e6, 1), in_use_mb=round(i.uordblks / 1e6, 1),
                   free_mb=round(i.fordblks / 1e6, 1), free_at_top_mb=round(i.keepcost / 1e6, 1), free_pieces=i.ordblks)
    except (OSError, AttributeError):
        pass
    out["jemalloc"] = dict(web_allocator.STATE)
    return out


def reading(base):
    import membudget
    t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    m = membudget.process_memory()
    doc = {"at": t, "process_mb": m.get("server_rss_mb"), "container_anon_mb": m.get("container_anon_mb"), "threads": threading.active_count(),
           "allocator": allocator(), "mappings": mappings(), "holders": holders(base)}
    return doc


def view(base):
    """The last reading, and a new one in the background when it is older than a minute."""
    def run():
        try:
            STATE["last"] = reading(base)
            STATE["made"] = time.time()
        except Exception as e:                     # noqa: BLE001 - shown on the admin page
            STATE["error"] = f"{type(e).__name__}: {e}"[:200]
        finally:
            STATE["running"] = False
    with _ONE:
        if not STATE["running"] and time.time() - STATE.get("made", 0) > 60:
            STATE["running"] = True
            threading.Thread(target=run, daemon=True, name="memory-map").start()
    return {"running": STATE["running"], "error": STATE.get("error"), "reading": STATE["last"]}
