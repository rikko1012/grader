"""Time one NHL price-history turn without touching any member snapshot.

Stages are sequential. Box, split and lookup are inside rows. Off_cpu is the
gap between elapsed time and thread CPU, not proof of any particular I/O.
No row, reader, source path, name or identifier is ever retained.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter_ns, thread_time_ns

SWITCH = "SPORTS_NHL_PP_TIMING_0101"
current = ContextVar("nhl_pp_clock", default=None)
STAGES = ("setup", "verify", "plan", "rows", "detach", "seal")
READS = ("lookup", "box", "split")
# Earlier sports include publication and verification. NHL's own clock starts
# with the mandatory quote, receipt and packaging work that precedes logs.
BEFORE = ("wnba", "cbb", "cfb", "mlb", "valorant", "cod", "inputs", "sources", "joins", "pack")
BEFORE_NAMES = frozenset(f"nhl_before_{k}_{unit}_ms" for k in BEFORE for unit in ("wall", "off_cpu"))
NAMES = frozenset(
    {f"nhl_pp_{key}_{unit}_ms" for key in STAGES for unit in ("wall", "off_cpu")}
    | {f"nhl_pp_{key}_{unit}_ms" for key in READS for unit in ("sum", "max")}
)


class Before:
    """One member.run pass, from the shared timer to the NHL research call."""
    def __init__(self):
        self.last = None
        self.out = {}
        self.tick, self.cpu = perf_counter_ns(), thread_time_ns()

    def enter(self, sport):
        if self.last is not None:
            self.finish(self.last)
        self.last = sport

    def finish(self, key):
        tick, cpu = perf_counter_ns(), thread_time_ns()
        elapsed = tick - self.tick
        wait = max(0, elapsed - (cpu - self.cpu))
        self.tick, self.cpu = tick, cpu
        if key in BEFORE:
            for suffix, ns in (("wall", elapsed), ("off_cpu", wait)):
                if 0 <= ns <= 100_000_000_000_000:
                    self.out[f"nhl_before_{key}_{suffix}_ms"] = ns // 1_000_000


class Clock:
    def __init__(self, before=None):
        self.before = before
        self.marks = {}
        self.reads = {name: [0, 0] for name in READS}

    def start(self):
        self.tick = perf_counter_ns()
        self.cpu = thread_time_ns()

    def mark(self, name):
        t, c = perf_counter_ns(), thread_time_ns()
        wall = t - self.tick
        self.marks[name] = (wall, max(0, wall - (c - self.cpu)))
        self.tick, self.cpu = t, c

    def wrap(self, name, read):
        values = self.reads[name]

        def timed(*args, **kwargs):
            start = perf_counter_ns()
            try:
                return read(*args, **kwargs)
            finally:
                elapsed = perf_counter_ns() - start
                values[0] += elapsed
                values[1] = max(values[1], elapsed)
        return timed

    def counts(self):
        if "rows" not in self.marks:
            return {}
        out = {}
        for key, (wall, off) in self.marks.items():
            out[f"nhl_pp_{key}_wall_ms"] = wall // 1_000_000
            out[f"nhl_pp_{key}_off_cpu_ms"] = off // 1_000_000
        for key, (total, largest) in self.reads.items():
            out[f"nhl_pp_{key}_sum_ms"] = total // 1_000_000
            out[f"nhl_pp_{key}_max_ms"] = largest // 1_000_000
        return {key: value for key, value in out.items() if key in NAMES and 0 <= value <= 100_000_000}


@contextmanager
def measure(before=None):
    clock = Clock(before)
    token = current.set(clock)
    try:
        yield clock
    finally:
        current.reset(token)
