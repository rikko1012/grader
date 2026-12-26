"""The health loop cannot restart a dead archive thread. Keep the same thread alive."""
import sqlite3

import pytest

from lol.center import worker


def test_store_failure_retries_in_place_and_closes_failed_setup(monkeypatch):
    delays, closed = [], []
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE, errors=[]))
    monkeypatch.setattr(worker.time, "sleep", delays.append)

    class Connection:
        def close(self):
            closed.append(self)

    connections = iter([Connection(), Connection()])

    def connect():
        if len(delays) < 7:
            raise sqlite3.OperationalError("database locked /private/path")
        return next(connections)

    def setup(_):
        if not closed:
            raise OSError("temporary disk failure /private/path")
        return 900

    monkeypatch.setattr(worker.store, "connect", connect)
    con, delay = worker._open_worker_store("build", setup)
    assert delay == 900 and len(closed) == 1 and con not in closed
    assert delays == [15, 30, 60, 120, 240, 300, 300, 300]
    assert all(row["where"] == "build:startup" and "/private" not in row["error"]
               for row in worker.STATE["errors"])


def test_market_poll_resumes_after_local_startup_without_ignoring_provider_backoff(monkeypatch):
    from lol.center import markets
    now = 900
    waits, calls = [], []
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE, errors=[], markets={}))
    monkeypatch.setattr(worker, "MKT_BACKOFF", {"underdog": {"fails": 1, "next": now + 120}})
    monkeypatch.setattr(worker.time, "time", lambda: now)

    def connect():
        if not waits:
            raise sqlite3.OperationalError("locked")
        return object()

    class Stop(BaseException):
        pass

    def sleep(delay):
        if waits:
            raise Stop()
        waits.append(delay)

    monkeypatch.setattr(worker.store, "connect", connect)
    monkeypatch.setattr(markets, "poll", lambda con, platform: calls.append(platform) or {"ok": True})
    monkeypatch.setattr(worker.time, "sleep", sleep)
    with pytest.raises(Stop):
        worker.markets_loop()
    assert waits == [15] and calls == ["prizepicks"]
    assert worker.MKT_BACKOFF["underdog"]["next"] == now + 120
