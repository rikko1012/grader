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
NAMES = frozenset(
    {f"nhl_pp_{key}_{unit}_ms" for key in STAGES for unit in ("wall", "off_cpu")}
    | {f"nhl_pp_{key}_{unit}_ms" for key in READS for unit in ("sum", "max")}
)


class Clock:
    def __init__(self):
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
def measure():
    clock = Clock()
    token = current.set(clock)
    try:
        yield clock
    finally:
        current.reset(token)
