"""es-stale-1211, the LoL worker side: lc-1 stamps its day only after a successful run and retries a failed / timed-out one with
bounded backoff (at most AUTOFIT_MAX_TRIES a day, never a second fit on success); a failed export (local rewrite or its Postgres
mirror) is retried alone with bounded backoff, never by repeating the build. Imports lol only (lol/tests/test_lol_isolation.py)."""
import subprocess
from datetime import datetime, timezone

import pytest


# ------------------------------------------------------------------------------------------------------------- lc-1 / export

class _Run:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        r = self.results.pop(0)
        if isinstance(r, BaseException):
            raise r
        return subprocess.CompletedProcess(cmd, r, '{"skipped": false, "rows": 5, "sha": "x", "on": [], "peak_rss_mb": 80.0}'
                                           if r == 0 else "", "" if r == 0 else "boom")


@pytest.fixture
def wcon(tmp_path, monkeypatch):
    from lol import cal
    from lol.center import store
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    monkeypatch.setattr(cal, "weights_path", lambda: tmp_path / "cal" / "weights.json")
    c = store.connect()
    yield c
    c.close()


def _at(h, m=5, day=28):
    return datetime(2026, 10, day, h, m, tzinfo=timezone.utc)


def test_lc1_timeout_is_retried_with_backoff_and_succeeds_once(wcon):
    from lol.center import store, worker
    run = _Run(subprocess.TimeoutExpired("x", worker.AUTOFIT_TIMEOUT_S), 0, 0)
    r = worker.lc1_autofit(wcon, now=_at(6), run=run)
    assert r["code"] is None and "timeout" in r["error"] and r["try"] == 1 and len(run.calls) == 1
    assert store.get_meta(wcon, "lc1_autofit_day") is None                      # not stamped: the day is not done
    assert worker.lc1_autofit(wcon, now=_at(6, 20), run=run) is None and len(run.calls) == 1     # waits its 30 min
    r = worker.lc1_autofit(wcon, now=_at(6, 40), run=run)
    assert r["code"] == 0 and len(run.calls) == 2                               # the retry ran and succeeded
    assert store.get_meta(wcon, "lc1_autofit_day") == "2026-10-28"
    assert worker.lc1_autofit(wcon, now=_at(9), run=run) is None and len(run.calls) == 2         # never a second fit that day


def test_lc1_failures_are_bounded_per_day(wcon):
    from lol.center import store, worker
    run = _Run(1, 1, 1, 1, 0)
    assert worker.lc1_autofit(wcon, now=_at(6), run=run)["code"] == 1
    assert worker.lc1_autofit(wcon, now=_at(6, 40), run=run)["code"] == 1        # +30 min
    assert worker.lc1_autofit(wcon, now=_at(7, 20), run=run) is None             # next waits 60 min
    r = worker.lc1_autofit(wcon, now=_at(7, 45), run=run)
    assert r["code"] == 1 and r["try"] == 3 and r["retry_at"] is None
    assert worker.lc1_autofit(wcon, now=_at(23), run=run) is None and len(run.calls) == 3       # max 3 tries a day
    assert store.get_meta(wcon, "lc1_autofit_day") is None
    assert worker.lc1_autofit(wcon, now=_at(6, day=29), run=run)["code"] == 1    # a new day: tries again


def test_lc1_a_child_that_succeeded_is_never_fit_again(wcon):
    """The parent saw a failure but the child had completed (its state file holds this signature): the retry is a skip, no fit."""
    from lol import cal
    from lol.center import worker
    run = _Run(1)
    worker.lc1_autofit(wcon, now=_at(6), run=run)
    cal._write_json(cal.state_path(), {"signature": cal.settle_signature(wcon)})      # what the completed child writes
    r = worker.lc1_autofit(wcon, now=_at(7), run=run)
    assert r["skipped"] is True and len(run.calls) == 1


class _Export:
    def __init__(self, *results):
        self.results, self.calls = list(results), 0

    def export(self, con):
        self.calls += 1
        r = self.results.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def test_failed_lol_export_is_retried_alone_with_backoff(wcon, monkeypatch, tmp_path):
    from lol.center import store, worker
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE, errors=[]))
    calls = []

    class Build:
        @staticmethod
        def build(con):
            calls.append("build")
            store.set_meta(con, "dirty", None)                # the real build clears 'dirty' (build.py)
            con.commit()
            return {}

    class Cov:
        @staticmethod
        def refresh(con):
            return {}
    monkeypatch.setattr(worker, "OUT", tmp_path)
    ok = {"games": 1, "postgres": {"ok": True}, "at": "x"}
    ex = _Export(OSError("disk"), {"games": 1, "postgres": {"ok": False, "error": "conn"}}, ok)
    t = 1_000_000.0
    assert worker.build_window(wcon, Build, Cov)
    assert worker.export_step(wcon, ex, now=t) is None and ex.calls == 1          # failed: pending, retry in 5 min
    p = store.get_meta(wcon, "export_pending")
    assert p["tries"] == 1 and p["next"] == t + worker.EXPORT_RETRY_S and "OSError" in p["last_error"]
    assert worker.export_step(wcon, ex, now=t + 60) is None and ex.calls == 1     # not due
    assert worker.export_step(wcon, ex, now=t + 301) is None and ex.calls == 2    # the mirror failed: still pending, 10 min
    assert store.get_meta(wcon, "export_pending")["next"] == t + 301 + 2 * worker.EXPORT_RETRY_S
    assert worker.export_step(wcon, ex, now=t + 301 + 601) == ok and ex.calls == 3
    assert store.get_meta(wcon, "export_pending") is None and calls == ["build"]  # the build ran once; the export alone was retried
    assert worker.export_step(wcon, ex, now=t + 99999) is None and ex.calls == 3  # nothing pending: nothing runs


def test_export_backoff_is_capped_at_the_build_cadence(wcon, monkeypatch):
    from lol.center import store, worker
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE, errors=[]))
    store.set_meta(wcon, "export_pending", {"since": "x", "tries": 6, "next": 0})
    wcon.commit()
    worker.export_step(wcon, _Export(OSError("x")), now=5000.0)
    assert store.get_meta(wcon, "export_pending")["next"] == 5000.0 + worker.BUILD_EVERY_S
