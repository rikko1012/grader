"""Bound repeated XZ reads during a single NBA/NFL correction pass.

Only the representation of an immutable, evicted archive file changes. The archive still
selects every row through the same SQLite views. Nothing here caches offers, heads or results.
"""

import json
import os
import zlib
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import islice
from time import perf_counter

_ACTIVE = ContextVar("settlement_archive_reads", default=None)
MAX_FILES = 512
BLOCK = 16
HOT_BLOCKS = 4


class Pass:
    def __init__(self, compact):
        self.enabled = compact and os.environ.get("SPORTS_SETTLE_REUSE_1215", "1").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        self.seen = {}
        self.loads = 0
        self.packed = 0
        self.load_s = 0.0
        self.read_cost = {}

    @contextmanager
    def reading(self):
        token = _ACTIVE.set(self if self.enabled else None)
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    def stats(self):
        return {
            "enabled": self.enabled,
            "loads": self.loads,
            "packed": self.packed,
            "load_s": round(self.load_s, 4),
            **{key: round(value, 4) for key, value in self.read_cost.items()},
        }


def timing(narrow, select_s, payload_s, decode_s):
    scope = _ACTIVE.get()
    if scope is not None:
        cost = scope.read_cost
        for key, value in (("narrow_events", int(narrow)), ("fallback_events", int(not narrow)),
                           ("select_s", select_s), ("payload_s", payload_s), ("decode_s", decode_s)):
            cost[key] = cost.get(key, 0) + value


@contextmanager
def loading(key):
    """Count archive decompression separately from candidate selection and row decoding."""
    scope = _ACTIVE.get()
    if scope is None:
        yield False
        return
    start = perf_counter()
    try:
        yield pack_on_miss(key)
    finally:
        scope.load_s += perf_counter() - start


def pack_on_miss(key):
    """Only pay for packing on the second miss. If even the packed file is evicted,
    don't pay for it repeatedly. Never allocate unbounded per-pass metadata.
    """
    scope = _ACTIVE.get()
    if scope is None:
        return False
    scope.loads += 1
    seen = scope.seen
    if key not in seen:
        if len(seen) < MAX_FILES:
            seen[key] = 1
        return False
    if seen[key] == 1:
        seen[key] = 2
        scope.packed += 1
        return True
    return False


class Blocks:
    """Drop-in line lookup for the existing byte-budgeted file LRU.

    Stream the XZ input once into independently readable short blocks. Account for the
    decompressed working set as well as the compressed data. The immutable buffer tuple
    is safe to replace after another reader has retained a local reference.
    """

    __slots__ = ("buffers", "count", "last", "packed", "size")

    def __init__(self, stream):
        self.count = 0
        self.packed = []
        self.buffers = ()
        self.last = None
        peak = 0
        cost = 0
        while lines := list(islice(stream, BLOCK)):
            raw = b"".join(lines)
            data = zlib.compress(raw, 1)
            self.packed.append(data)
            self.count += len(lines)
            cost += len(data) + 64
            peak = max(peak, len(raw))
        self.size = cost + min(HOT_BLOCKS, len(self.packed)) * (peak + BLOCK * 48) + peak + 2048

    def __len__(self):
        return self.count

    def __getitem__(self, i):
        if i < 0:
            i += self.count
        if i < 0 or i >= self.count:
            raise IndexError(i)
        prior = self.last
        if prior and prior[0] == i:
            return prior[1]
        index, offset = divmod(i, BLOCK)
        buffers = self.buffers
        for key, lines in buffers:
            if key == index:
                break
        else:
            lines = zlib.decompress(self.packed[index]).split(b"\n")
            self.buffers = ((index, lines),) + buffers[: HOT_BLOCKS - 1]
        row = json.loads(lines[offset])
        self.last = (i, row)
        return row
