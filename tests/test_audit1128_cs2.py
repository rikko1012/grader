"""Audit 2026-11-28 (CS2 correctness): one reproducer per confirmed defect - each fails on origin/main ef3b2cd2."""
import json
from datetime import datetime, timedelta, timezone

import pytest


class _Stop(Exception):
    pass


class _FakeBO3:
    def __init__(self, *a, **k):
        pass

    def close(self):
        pass


def test_settlement_runs_when_the_slate_read_fails(monkeypatch):
    """Settlement ran once per preload pass, AFTER the slate fetch: a slate read that raised skipped it for the pass (and a
    slow regrade queue delayed it). It now has its own loop, independent of the slate."""
    import server
    calls = []
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: calls.append(1) or 2)
    monkeypatch.setattr(server, "BO3", _FakeBO3)
    monkeypatch.setattr(server, "cleanup", lambda: None)

    def bad_slate(*a, **k):
        raise RuntimeError("BO3.gg slate read failed")
    monkeypatch.setattr(server.cs2_scout, "slate", bad_slate)

    def stop(*a, **k):
        raise _Stop()
    monkeypatch.setattr(server.time, "sleep", stop)
    with pytest.raises(_Stop):
        server.preload_forever()
    loop = getattr(server, "settle_forever", None)
    if loop is not None:
        with pytest.raises(_Stop):
            loop()
    assert calls, "no settlement pass ran while the slate read was failing"
    assert server.PRELOAD_STATUS.get("settled_last_pass") == 2


def test_settle_pass_is_single_flight(monkeypatch):
    import server
    monkeypatch.setattr(server, "BO3", _FakeBO3)
    monkeypatch.setattr(server.picklog, "settle", lambda b, mr: 1)
    assert server._SETTLE_LOCK.acquire(blocking=False)
    try:
        assert server.settle_pass() is None            # another pass is running: this one does nothing
    finally:
        server._SETTLE_LOCK.release()
    assert server.settle_pass() == 1
