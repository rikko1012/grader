"""Bounded thread waves for concurrency tests (Codex 2026-12-02, after unbounded review probes froze the desktop).

wave(fn, n, deadline_s): n daemon threads run fn(i) together behind a TIMED barrier; ONE shared monotonic deadline bounds
the barrier wait and every join; a worker exception aborts the barrier (no participant waits forever) and is raised in
the test; a thread still alive at the deadline fails the test instead of hanging it. Returns [fn(0), ..., fn(n-1)].
Load tests that use it should still run one wave at a time and assert counts, never timings, under concurrent load."""
import threading
import time


class WaveError(AssertionError):
    pass


def wave(fn, n, deadline_s=60.0, barrier=True, name="wave"):
    end = time.monotonic() + deadline_s
    bar = threading.Barrier(n) if barrier else None
    out, errs = [None] * n, []

    def run(i):
        try:
            if bar is not None:
                bar.wait(timeout=max(0.0, end - time.monotonic()))
            out[i] = fn(i)
        except BaseException as e:                       # surfaced below; a broken barrier releases every waiter
            errs.append((i, e))
            if bar is not None:
                bar.abort()

    ts = [threading.Thread(target=run, args=(i,), name=f"{name}-{i}", daemon=True) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(max(0.0, end - time.monotonic()))
    alive = sum(t.is_alive() for t in ts)
    if alive:
        if bar is not None:
            bar.abort()
        raise WaveError(f"{alive} of {n} threads still running at the {deadline_s:.0f} s wave deadline")
    real = [(i, e) for i, e in errs if not isinstance(e, threading.BrokenBarrierError)] or errs
    if real:
        i, e = real[0]
        raise WaveError(f"{len(real)} worker error(s); first in thread {i}: {e!r}") from e
    return out
